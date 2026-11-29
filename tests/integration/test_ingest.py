"""入库管道的集成测试：并发领取、僵死接管、无空窗切换、向量复用、上传全流程。"""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings, StorageSettings
from app.db.models import Chunk, Document, IngestJob, Space
from app.db.models.enums import Clearance, DocStatus, JobStatus, Visibility
from app.ingest import repository
from app.ingest.parser import TextParser
from app.ingest.pipeline import IngestServices, run_pipeline
from app.rag.tokenizer import to_search_text
from app.services.storage import LocalStorage
from tests.fakes import FakeEmbedder

pytestmark = pytest.mark.integration

SAMPLE_MD = """# 员工差旅管理制度

## 第一章 总则

本办法适用于全体员工的因公差旅管理，包括交通、住宿、餐饮等费用的报销标准
与审批流程。为了规范差旅行为、控制费用支出、保障员工出差期间的工作与生活，
特制定本办法。各部门应组织学习并严格执行，各分支机构参照执行，执行中发现
的问题请及时反馈人力资源部。

## 第二章 住宿标准

一线城市每日不超过 600 元，二线城市每日不超过 400 元。入住时需提供发票与水单，
超标部分不予报销，特殊情形需事先报备并经部门总监批准。同一城市连续住宿超过
七个自然日的，超出部分标准下浮百分之二十，由财务部按月复核执行情况并通报。
"""


async def _align_space(db: AsyncSession, demo: dict, embedder: FakeEmbedder) -> None:
    # 种子空间记录的是真实模型名；测试用假实现，需要对齐才能通过一致性校验
    space = await db.get(Space, demo["space:company-policy"])
    assert space is not None
    space.embedding_model = embedder.name
    space.embedding_dim = embedder.dim
    await db.commit()


async def _make_document(
    db: AsyncSession, demo: dict, *, content: str, storage: LocalStorage
) -> Document:
    key = await storage.save(content.encode("utf-8"), ".md")
    document = Document(
        space_id=demo["space:company-policy"],
        title="员工差旅管理制度",
        file_name="travel.md",
        mime_type="text/markdown",
        storage_key=key,
        sha256="0" * 64,
        size_bytes=len(content),
        status=DocStatus.QUEUED,
        visibility=Visibility.PUBLIC,
        department_ids=[],
        clearance=Clearance.INTERNAL,
        uploaded_by=demo["user:admin"],
    )
    db.add(document)
    await db.flush()
    job = IngestJob(
        document_id=document.id,
        status=JobStatus.QUEUED,
        max_attempt=3,
        not_before=datetime.now(UTC),
    )
    db.add(job)
    await db.commit()
    return document


def _services(tmp_path: Path, settings: Settings, embedder: FakeEmbedder) -> IngestServices:
    return IngestServices(
        parser=TextParser(),
        embedder=embedder,
        storage=LocalStorage(str(tmp_path)),
        settings=settings,
    )


async def _claimed(job: IngestJob, document: Document, db: AsyncSession) -> repository.ClaimedJob:
    # switch_version 只在任务处于 running 时生效；手动领取要模拟 claim_job 的状态变更
    job.status = JobStatus.RUNNING
    job.locked_by = "w0"
    job.started_at = datetime.now(UTC)
    await db.commit()
    return repository.ClaimedJob(
        id=job.id, document_id=document.id, attempt=1, max_attempt=3, locked_by="w0"
    )


async def _ingest(
    engine: AsyncEngine,
    db: AsyncSession,
    demo: dict,
    tmp_path: Path,
    settings: Settings,
) -> tuple[Document, IngestJob, FakeEmbedder, IngestServices]:
    embedder = FakeEmbedder()
    await _align_space(db, demo, embedder)
    services = _services(tmp_path, settings, embedder)
    document = await _make_document(
        db, demo, content=SAMPLE_MD, storage=LocalStorage(str(tmp_path))
    )
    job = (
        await db.execute(select(IngestJob).where(IngestJob.document_id == document.id))
    ).scalar_one()
    await run_pipeline(engine, services, await _claimed(job, document, db))
    # 管道通过独立会话提交，刷新本会话的缓存对象
    await db.refresh(document)
    await db.refresh(job)
    return document, job, embedder, services


async def test_claim_concurrency(
    engine: AsyncEngine, db: AsyncSession, demo: dict, settings: Settings, tmp_path: Path
) -> None:
    storage = LocalStorage(str(tmp_path))
    for i in range(5):
        await _make_document(db, demo, content=f"# 文档{i}\n\n内容{i}", storage=storage)
    results = await asyncio.gather(
        *(repository.claim_job(engine, worker_id=f"w{i}", settings=settings) for i in range(3))
    )
    claimed_ids = {job.id for job in results if job is not None}
    assert len(claimed_ids) == 3, "并发领取不能拿到同一个任务"
    remaining = await db.scalar(
        select(func.count()).select_from(IngestJob).where(IngestJob.status == JobStatus.QUEUED)
    )
    assert remaining == 2


async def test_stale_job_takeover(
    engine: AsyncEngine, db: AsyncSession, demo: dict, settings: Settings, tmp_path: Path
) -> None:
    document = await _make_document(
        db, demo, content=SAMPLE_MD, storage=LocalStorage(str(tmp_path))
    )
    job = (
        await db.execute(select(IngestJob).where(IngestJob.document_id == document.id))
    ).scalar_one()
    # 模拟 worker 心跳超时后崩溃：running 且 locked_at 很久以前
    job.status = JobStatus.RUNNING
    job.locked_by = "dead-worker"
    job.locked_at = datetime.now(UTC) - timedelta(seconds=settings.ingest.stale_seconds + 30)
    await db.commit()

    claimed = await repository.claim_job(engine, worker_id="new-worker", settings=settings)
    assert claimed is not None and claimed.id == job.id


async def test_upload_markdown_to_ready(
    make_client, db: AsyncSession, demo: dict, engine: AsyncEngine, tmp_path: Path
) -> None:
    client_settings = Settings(storage=StorageSettings(raw_dir=str(tmp_path)))
    document, job, embedder, services = await _ingest(engine, db, demo, tmp_path, client_settings)
    _ = services

    assert document.status == DocStatus.READY
    assert document.ingest_version == 1
    assert embedder.calls >= 1
    chunks = (
        (
            await db.execute(
                select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.seq)
            )
        )
        .scalars()
        .all()
    )
    assert len(chunks) >= 2, "样例文档应切出至少两个分块"
    assert all(chunk.heading_path for chunk in chunks)
    assert all(chunk.search_text for chunk in chunks)
    assert all(len(chunk.embedding) == 1024 for chunk in chunks)
    assert chunks[0].heading_path[0] == "员工差旅管理制度"
    assert chunks[0].search_text == to_search_text(
        " / ".join(chunks[0].heading_path) + "\n" + chunks[0].content
    )
    assert job.status == JobStatus.SUCCEEDED

    # 通过 API 也能查到任务与文档
    async with make_client(client_settings) as client:
        from tests.integration.conftest import auth_header, login

        token = await login(client, "admin")
        resp = await client.get(f"/api/v1/jobs/{job.id}", headers=auth_header(token))
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "succeeded"


async def test_document_file_preview_and_acl(
    make_client, db: AsyncSession, demo: dict, tmp_path: Path
) -> None:
    storage = LocalStorage(str(tmp_path))
    content = "# 财务报销制度\n\n发票需在 30 天内提交。"
    key = await storage.save(content.encode("utf-8"), ".md")
    document = Document(
        space_id=demo["space:finance-internal"],
        title="财务报销制度",
        file_name="报销制度.md",
        mime_type="text/markdown",
        storage_key=key,
        sha256="1" * 64,
        size_bytes=len(content),
        status=DocStatus.QUEUED,
        visibility=Visibility.PUBLIC,
        department_ids=[],
        clearance=Clearance.INTERNAL,
        uploaded_by=demo["user:alice"],
    )
    db.add(document)
    await db.commit()

    client_settings = Settings(storage=StorageSettings(raw_dir=str(tmp_path)))
    async with make_client(client_settings) as client:
        from tests.integration.conftest import auth_header, login

        # 空间 viewer 可以内联预览原始文件
        token = await login(client, "eve")
        resp = await client.get(f"/api/v1/documents/{document.id}/file", headers=auth_header(token))
        assert resp.status_code == 200, resp.text
        assert resp.text == content
        assert "inline" in resp.headers["content-disposition"]

        # download=true 时按附件返回
        resp = await client.get(
            f"/api/v1/documents/{document.id}/file?download=true", headers=auth_header(token)
        )
        assert resp.status_code == 200
        assert "attachment" in resp.headers["content-disposition"]

        # 非空间成员读不到，与文档详情一致统一 404
        bob_token = await login(client, "bob")
        resp = await client.get(
            f"/api/v1/documents/{document.id}/file", headers=auth_header(bob_token)
        )
        assert resp.status_code == 404


async def test_embedding_reuse_on_reprocess(
    engine: AsyncEngine, db: AsyncSession, demo: dict, tmp_path: Path, settings: Settings
) -> None:
    document, _job, embedder, _ingest_services = await _ingest(engine, db, demo, tmp_path, settings)
    first_calls = embedder.calls
    assert first_calls >= 1

    # 改动一处正文后重跑：内容哈希未变的分块不应再次调用 Embedding
    path = LocalStorage(str(tmp_path)).path_of(document.storage_key)
    changed = SAMPLE_MD.replace("特殊情形需事先报备", "特殊情形需事先报备并由总监加签")
    await asyncio.to_thread(path.write_text, changed, "utf-8")
    reprocess_job = IngestJob(
        document_id=document.id,
        status=JobStatus.QUEUED,
        max_attempt=3,
        not_before=datetime.now(UTC),
    )
    db.add(reprocess_job)
    await db.commit()
    embedder.reset_counters()
    services = _services(tmp_path, settings, embedder)
    await run_pipeline(engine, services, await _claimed(reprocess_job, document, db))

    chunks_v2 = (
        (await db.execute(select(Chunk).where(Chunk.document_id == document.id))).scalars().all()
    )
    assert all(chunk.version == 2 for chunk in chunks_v2)
    # 改了内容的单块文档只重新向量化一次
    assert embedder.calls == 1
    assert len(embedder.embedded_texts) == 1


async def test_no_empty_window_during_reprocess(
    engine: AsyncEngine, db: AsyncSession, demo: dict, tmp_path: Path, settings: Settings
) -> None:
    document, _job, _embedder, services = await _ingest(engine, db, demo, tmp_path, settings)

    # 并发读取循环：重建期间任何一次读取都不应看到 0 个分块
    observations: list[int] = []
    stop = asyncio.Event()
    reader_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def reader() -> None:
        while not stop.is_set():
            async with reader_factory() as session:
                count = await session.scalar(
                    select(func.count()).select_from(Chunk).where(Chunk.document_id == document.id)
                )
            observations.append(count or 0)
            await asyncio.sleep(0.005)

    reader_task = asyncio.create_task(reader())
    changed = SAMPLE_MD + "\n## 附则\n\n本办法自发布之日起执行，由人力资源部负责解释。"
    path = LocalStorage(str(tmp_path)).path_of(document.storage_key)
    await asyncio.to_thread(path.write_text, changed, "utf-8")
    reprocess_job = IngestJob(
        document_id=document.id,
        status=JobStatus.QUEUED,
        max_attempt=3,
        not_before=datetime.now(UTC),
    )
    db.add(reprocess_job)
    await db.commit()
    await run_pipeline(engine, services, await _claimed(reprocess_job, document, db))
    stop.set()
    await reader_task

    # 读取次数取决于管道速度，核心不变量是任何一次读取都非空
    assert len(observations) >= 3
    assert 0 not in observations, f"重建期间出现了空窗：{observations}"


async def test_permission_update_syncs_chunks(
    engine: AsyncEngine, db: AsyncSession, demo: dict, tmp_path: Path, settings: Settings
) -> None:
    from app.services.documents import sync_chunk_permissions

    document, _job, _embedder, _services = await _ingest(engine, db, demo, tmp_path, settings)

    dept_id = demo["dept:finance"]
    document.visibility = Visibility.DEPARTMENT
    document.department_ids = [dept_id]
    document.clearance = Clearance.CONFIDENTIAL
    await sync_chunk_permissions(db, document)
    await db.commit()

    chunks = (
        (await db.execute(select(Chunk).where(Chunk.document_id == document.id))).scalars().all()
    )
    assert all(chunk.visibility == Visibility.DEPARTMENT for chunk in chunks)
    assert all(chunk.department_ids == [dept_id] for chunk in chunks)
    assert all(chunk.clearance == Clearance.CONFIDENTIAL for chunk in chunks)


async def test_failed_job_requeues_with_backoff(
    engine: AsyncEngine, db: AsyncSession, demo: dict, tmp_path: Path, settings: Settings
) -> None:
    document = await _make_document(
        db, demo, content=SAMPLE_MD, storage=LocalStorage(str(tmp_path))
    )
    job = (
        await db.execute(select(IngestJob).where(IngestJob.document_id == document.id))
    ).scalar_one()
    # requeue 的条件是任务仍处于 running 且未被其他 worker 接管
    job.status = JobStatus.RUNNING
    job.locked_by = "w0"
    await db.commit()
    claimed = repository.ClaimedJob(
        id=job.id, document_id=document.id, attempt=1, max_attempt=3, locked_by="w0"
    )
    await repository.requeue_or_fail(engine, claimed, settings=settings, error="解析失败")
    await db.refresh(job)
    assert job.status == JobStatus.QUEUED
    assert job.last_error == "解析失败"
    assert job.not_before > datetime.now(UTC) - timedelta(seconds=1)

    # 达到重试上限后置为 failed
    job.status = JobStatus.RUNNING
    job.locked_by = "w0"
    await db.commit()
    claimed2 = repository.ClaimedJob(
        id=job.id, document_id=document.id, attempt=3, max_attempt=3, locked_by="w0"
    )
    await repository.requeue_or_fail(engine, claimed2, settings=settings, error="仍然失败")
    await db.refresh(job)
    assert job.status == JobStatus.FAILED
    document_after = await db.get(Document, document.id)
    assert document_after is not None
    await db.refresh(document_after)
    assert document_after.status == DocStatus.FAILED
