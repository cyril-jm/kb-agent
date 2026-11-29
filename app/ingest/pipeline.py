"""入库管道：解析 → 切分 → 分词 → 向量化（含复用）→ 版本化切换。

设计底线：重建索引期间文档始终可检索，失败不影响旧版本。
解析、切分、向量化都在数据库事务之外完成，最后用一个短事务整体切换。
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar, cast

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.config import Settings
from app.db.models import Chunk, Document, Space
from app.ingest import repository
from app.ingest.chunker import ChunkDraft, chunk_markdown, content_hash_of, embed_text
from app.ingest.errors import PermanentIngestError
from app.ingest.parser import DocumentParser
from app.rag.embedder import Embedder
from app.rag.tokenizer import to_search_text
from app.services.storage import ObjectStorage

logger = structlog.get_logger(__name__)

# 正文有效字符低于该值视为解析失败，常见于关闭了 OCR 的纯图片 PDF
_MIN_EFFECTIVE_CHARS = 50


@dataclass
class IngestServices:
    parser: DocumentParser
    embedder: Embedder
    storage: ObjectStorage
    settings: Settings

    async def aclose(self) -> None:
        close = getattr(self.embedder, "aclose", None)
        if close is not None:
            await close()


def build_ingest_services(settings: Settings) -> IngestServices:
    from app.ingest.parser import RouterParser
    from app.rag.embedder import OpenAICompatibleEmbedder
    from app.services.storage import LocalStorage

    return IngestServices(
        parser=RouterParser(settings),
        embedder=OpenAICompatibleEmbedder(settings),
        storage=LocalStorage(settings.storage.raw_dir),
        settings=settings,
    )


_F = TypeVar("_F", bound=Callable[..., Any])


def _observe_ingest() -> Callable[[_F], _F]:
    """入库链路一个任务一个 trace。

    Langfuse 由进程入口显式初始化；调用时才检查初始化状态，未配置就透传，
    避免 SDK 每次调用都尝试初始化空客户端并打印告警（测试与 CI 不需要 Langfuse）。
    """
    import functools

    def decorate(fn: _F) -> _F:
        @functools.wraps(fn)
        async def inner(*args: Any, **kwargs: Any) -> Any:
            from app.core.observability import lf_enabled

            if lf_enabled():
                from langfuse import observe

                return await cast("Any", observe(name="ingest_document")(fn))(*args, **kwargs)
            return await fn(*args, **kwargs)

        return cast("_F", inner)

    return decorate


@_observe_ingest()
async def run_pipeline(
    engine: AsyncEngine, services: IngestServices, job: repository.ClaimedJob
) -> None:
    settings = services.settings
    factory = async_sessionmaker(engine, expire_on_commit=False)

    # 各阶段用独立的短会话，不长期占用连接
    async with factory() as session:
        document = await repository.load_document_for_ingest(session, job.document_id)
        space = await session.get(Space, document.space_id) if document else None
    if document is None:
        # 文档被删除时任务行级联删除，本条任务已不存在，放弃即可
        logger.warning("ingest_document_missing", job_id=str(job.id))
        return
    if space is None:
        await repository.fail_job_permanent(engine, job, "所属空间不存在")
        return

    # 不同模型的向量不能放在同一列里比较，模型不一致直接失败
    if (
        space.embedding_model != services.embedder.name
        or space.embedding_dim != services.embedder.dim
    ):
        await repository.fail_job_permanent(
            engine,
            job,
            f"空间向量模型配置不一致：space=({space.embedding_model},{space.embedding_dim})"
            f" 当前=({services.embedder.name},{services.embedder.dim})",
        )
        return

    await repository.update_progress(factory, job.id, "parsing")
    path = services.storage.path_of(document.storage_key)
    if not path.exists():
        await repository.fail_job_permanent(engine, job, "原始文件丢失，无法重建索引")
        return
    parsed = await services.parser.parse(path, document.mime_type)
    effective = sum(len(line) for line in parsed.markdown.splitlines())
    if effective < _MIN_EFFECTIVE_CHARS:
        raise PermanentIngestError("未解析到有效正文（可能为纯图片 PDF，需开启 OCR）")
    if parsed.page_count > settings.ingest.max_pages:
        raise PermanentIngestError(
            f"文档页数 {parsed.page_count} 超过上限 {settings.ingest.max_pages}，请拆分文档"
        )

    await repository.update_progress(factory, job.id, "chunking")
    drafts = chunk_markdown(
        parsed.markdown,
        max_chars=settings.chunking.max_chars,
        min_chars=settings.chunking.min_chars,
        overlap_chars=settings.chunking.overlap_chars,
    )
    if len(drafts) > settings.ingest.max_chunks:
        raise PermanentIngestError(
            f"分块数 {len(drafts)} 超过上限 {settings.ingest.max_chunks}，请拆分文档"
        )

    embed_inputs = [embed_text(draft.heading_path, draft.content) for draft in drafts]
    hashes = [content_hash_of(draft.heading_path, draft.content) for draft in drafts]
    search_texts = [to_search_text(text) for text in embed_inputs]

    # 向量复用：内容哈希相同的分块不再调用 Embedding 接口
    base_version = document.ingest_version
    await repository.update_progress(factory, job.id, "embedding", total=len(drafts))
    async with factory() as session:
        old_vectors = await repository.old_embeddings(session, document.id, base_version)
    stale_indices = [i for i, h in enumerate(hashes) if h not in old_vectors]
    if stale_indices:
        new_vectors = await services.embedder.embed_documents(
            [embed_inputs[i] for i in stale_indices]
        )
        for i, vector in zip(stale_indices, new_vectors, strict=True):
            old_vectors[hashes[i]] = vector
        await repository.update_progress(
            factory, job.id, "embedding", done=len(drafts), total=len(drafts)
        )
    vectors = [old_vectors[h] for h in hashes]

    merged_hash = hashlib.sha256("".join(sorted(hashes)).encode("utf-8")).hexdigest()
    chunks = [
        _build_chunk_row(
            document=document,
            draft=draft,
            version=base_version + 1,
            search_text=search_texts[i],
            content_hash=hashes[i],
            embedding=vectors[i],
            embedding_model=services.embedder.name,
        )
        for i, draft in enumerate(drafts)
    ]

    await repository.update_progress(factory, job.id, "indexing", total=len(drafts))
    async with factory() as session:
        switched = await repository.switch_version(
            session,
            job_id=job.id,
            document_id=document.id,
            new_version=base_version + 1,
            base_version=base_version,
            chunks=chunks,
            page_count=parsed.page_count,
            merged_content_hash=merged_hash,
            warnings=parsed.warnings,
        )
    if not switched:
        # 任务被取消或被接管：放弃本轮，不报错
        logger.info("ingest_switch_abandoned", job_id=str(job.id))


def _build_chunk_row(
    *,
    document: Document,
    draft: ChunkDraft,
    version: int,
    search_text: str,
    content_hash: str,
    embedding: list[float],
    embedding_model: str,
) -> Chunk:
    return Chunk(
        document_id=document.id,
        space_id=document.space_id,
        version=version,
        seq=draft.seq,
        content=draft.content,
        content_type=draft.content_type,
        heading_path=draft.heading_path,
        page_start=draft.page_start,
        page_end=draft.page_end,
        char_count=draft.char_count,
        content_hash=content_hash,
        search_text=search_text,
        embedding=embedding,
        embedding_model=embedding_model,
        # 权限字段从文档行复制，文档权限变更时由接口同步到这里
        visibility=document.visibility,
        department_ids=list(document.department_ids),
        owner_id=document.uploaded_by,
        clearance=document.clearance,
    )
