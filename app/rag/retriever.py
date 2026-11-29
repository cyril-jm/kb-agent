"""混合检索：向量与关键词两路并发，RRF 融合，Rerank 重排，两级降级。

权限谓词在进入任何一路之前就已经确定，两路使用同一个对象；
降级时权限谓词照常生效，降级不等于放宽权限。
"""

import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import ColumnElement, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.observability import span
from app.db.models import Chunk, Document
from app.rag.acl_predicate import build_acl_predicate
from app.rag.embedder import Embedder
from app.rag.fusion import rrf_fuse
from app.rag.keyword import PgFtsKeywordSearch
from app.rag.reranker import Reranker, RerankUnavailableError
from app.rag.tokenizer import tokenize
from app.rag.vector import ChannelHit, VectorSearch
from app.services.acl import AccessScope

logger = structlog.get_logger(__name__)


class RetrievalUnavailableError(Exception):
    """两路召回都失败：问答图会明确告知检索服务暂时不可用。"""


@dataclass(frozen=True)
class QuerySpec:
    """一个检索词。原问题权重 1.0，改写扩展的查询默认 0.8。"""

    text: str
    weight: float = 1.0


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    space_id: str
    title: str
    file_name: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    content: str
    vector_rank: int | None = None
    keyword_rank: int | None = None
    rrf_score: float = 0.0
    rerank_score: float | None = None


@dataclass
class RetrievalResult:
    hits: list[RetrievedChunk] = field(default_factory=list)
    degraded: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)


class HybridRetriever:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        embedder: Embedder,
        reranker: Reranker,
        settings: Settings,
    ) -> None:
        self._factory = session_factory
        self._embedder = embedder
        self._reranker = reranker
        self._settings = settings
        self._vector = VectorSearch(settings)
        self._keyword = PgFtsKeywordSearch()

    @property
    def rerank_model(self) -> str:
        return self._reranker.name

    async def search(
        self,
        queries: Sequence[QuerySpec],
        scope: AccessScope,
        space_ids: Sequence[uuid.UUID],
        top_k: int | None = None,
        with_rerank: bool = True,
        channels: Sequence[str] = ("vector", "keyword"),
    ) -> RetrievalResult:
        # 检索整体作为一个 retriever 观测挂在当前 trace 下（权限范围本身可以记录，不记被过滤的内容）
        with span("hybrid_retriever", as_type="retriever") as retriever_span:
            result = await self._search_inner(
                queries, scope, space_ids, top_k, with_rerank, channels
            )
            retriever_span.update(
                input={"queries": [q.text for q in queries], "channels": list(channels)},
                output={
                    "hit_count": len(result.hits),
                    "chunk_ids": [h.chunk_id for h in result.hits],
                },
                metadata={
                    "kb.degraded": list(result.degraded),
                    "timings": dict(result.timings),
                },
            )
            return result

    async def _search_inner(
        self,
        queries: Sequence[QuerySpec],
        scope: AccessScope,
        space_ids: Sequence[uuid.UUID],
        top_k: int | None,
        with_rerank: bool,
        channels: Sequence[str],
    ) -> RetrievalResult:
        retrieval = self._settings.retrieval
        top_k = top_k or retrieval.top_k
        result = RetrievalResult()

        acl = build_acl_predicate(scope, space_ids)
        started = time.perf_counter()

        # 查询预处理：分词与向量化并发
        tokens_list: list[list[str]] = [tokenize(q.text) for q in queries]
        try:
            with span("embed_query", as_type="embedding") as embed_span:
                vectors: list[list[float] | None] = list(
                    await self._embedder.embed_documents([q.text for q in queries])
                )
                embed_span.update(input={"queries": len(queries)}, output={"dim": len(vectors)})
        except Exception as exc:
            logger.warning("query_embed_failed", error=str(exc))
            vectors = [None] * len(queries)
            result.degraded.append("vector_unavailable")

        # 两路召回；多个查询在同一个事务里执行。channel_tags 记录每路归属
        rankings: list[list[ChannelHit]] = []
        channel_tags: list[str] = []
        async with self._factory() as session, session.begin():
            keyword_failed = False
            for i in range(len(queries)):
                query_vec = vectors[i]
                if "vector" in channels and query_vec is not None:
                    try:
                        rankings.append(
                            await self._vector.search(session, query_vec, acl, retrieval.vector_k)
                        )
                    except Exception as exc:
                        logger.warning("vector_channel_failed", error=str(exc))
                        rankings.append([])
                        if "vector_unavailable" not in result.degraded:
                            result.degraded.append("vector_unavailable")
                else:
                    rankings.append([])
                channel_tags.append("vector")

                tokens = tokens_list[i]
                if "keyword" in channels and tokens:
                    try:
                        rankings.append(
                            await self._keyword.search(session, tokens, acl, retrieval.keyword_k)
                        )
                    except Exception as exc:
                        logger.warning("keyword_channel_failed", error=str(exc))
                        keyword_failed = True
                        rankings.append([])
                else:
                    # 评测的单通道模式跳过不标记；正常检索没有有效词才标记
                    if "keyword" in channels:
                        result.degraded.append("keyword_skipped")
                    rankings.append([])
                channel_tags.append("keyword")
            if keyword_failed:
                result.degraded.append("keyword_unavailable")

            # 每个查询两路（向量、关键词）；权重 = 查询权重 × 通道权重
            weights: list[float] = []
            for query_spec in queries:
                weights.append(query_spec.weight)
                weights.append(retrieval.keyword_weight * query_spec.weight)
            # RRF 只看排名：先把每一路化简成 chunk_id 序列
            id_rankings = [[hit.chunk_id for hit in ranking] for ranking in rankings]
            with span("rrf_fuse") as fuse_span:
                fused = rrf_fuse(id_rankings, k=retrieval.rrf_k, weights=weights)
                fuse_span.update(
                    input={"channels": len(id_rankings)},
                    output={"fused": len(fused)},
                )

            candidates = fused[: retrieval.rerank_candidates]
            rows = await self._fetch_chunks(session, [cid for cid, _ in candidates], acl)

        result.timings["recall_ms"] = round((time.perf_counter() - started) * 1000, 1)

        if not rankings or all(not r for r in rankings):
            raise RetrievalUnavailableError("检索服务暂时不可用")

        rank_maps: dict[str, tuple[int | None, int | None]] = {}
        for ranking, channel in zip(rankings, channel_tags, strict=True):
            for hit in ranking:
                vector_rank, keyword_rank = rank_maps.get(hit.chunk_id, (None, None))
                if channel == "vector" and vector_rank is None:
                    rank_maps[hit.chunk_id] = (hit.rank, keyword_rank)
                elif channel == "keyword" and keyword_rank is None:
                    rank_maps[hit.chunk_id] = (vector_rank, hit.rank)

        by_id = {str(row[0]): row for row in rows}
        fused_scores = dict(candidates)
        ordered: list[RetrievedChunk] = []
        for chunk_id, score in fused_scores.items():
            row = by_id.get(chunk_id)
            if row is None:
                # 按 id 拉取时被权限条件排除，理论上不会发生（召回时已过滤），防御性跳过
                continue
            vector_rank, keyword_rank = rank_maps.get(chunk_id, (None, None))
            ordered.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    document_id=str(row[1]),
                    space_id=str(row[2]),
                    title=str(row[3]),
                    file_name=str(row[4]),
                    heading_path=list(row[5]),
                    page_start=row[6],
                    page_end=row[7],
                    content=str(row[8]),
                    vector_rank=vector_rank,
                    keyword_rank=keyword_rank,
                    rrf_score=score,
                )
            )

        # Rerank 重排：失败或超时降级为 RRF 排序，不做阈值截断
        if ordered and with_rerank:
            rerank_started = time.perf_counter()
            with span("rerank") as rerank_span:
                try:
                    scores = await self._reranker.rerank(
                        queries[0].text, [c.content for c in ordered]
                    )
                    for chunk, score in zip(ordered, scores, strict=True):
                        chunk.rerank_score = score
                    ordered.sort(key=lambda c: c.rerank_score or 0.0, reverse=True)
                    ordered = [
                        c for c in ordered if (c.rerank_score or 0.0) >= retrieval.rerank_min_score
                    ]
                    rerank_span.update(
                        input={"query": queries[0].text, "candidates": len(scores)},
                        output={
                            "kept": len(ordered),
                            "min_score": min((c.rerank_score or 0.0 for c in ordered), default=0.0),
                        },
                        metadata={"kb.rerank_model": self._reranker.name},
                    )
                except RerankUnavailableError as exc:
                    rerank_span.update(level="WARNING", status_message=str(exc))
                    result.degraded.append("rerank_unavailable")
            result.timings["rerank_ms"] = round((time.perf_counter() - rerank_started) * 1000, 1)

        result.hits = ordered[:top_k]
        return result

    async def explain(
        self, query: str, scope: AccessScope, space_ids: Sequence[uuid.UUID]
    ) -> list[str]:
        """EXPLAIN 向量查询，确认执行方式是否符合预期（走索引还是顺序扫描）。"""
        from sqlalchemy.dialects import postgresql

        vec = await self._embedder.embed_query(query)
        acl = build_acl_predicate(scope, space_ids)
        async with self._factory() as session, session.begin():
            distance = Chunk.embedding.cosine_distance(vec)
            stmt = (
                select(Chunk.id)
                .where(acl)
                .order_by(distance)
                .limit(self._settings.retrieval.vector_k)
            )
            # 参数以字面量编译：向量、UUID 都是服务端生成的值，无用户可控文本
            compiled = str(
                stmt.compile(
                    dialect=postgresql.dialect(),  # type: ignore[no-untyped-call]
                    compile_kwargs={"literal_binds": True},
                )
            )
            result = await session.execute(text(f"EXPLAIN {compiled}"))
            rows: list[Any] = list(result)
            return [str(row[0]) for row in rows]

    async def _fetch_chunks(
        self, session: AsyncSession, chunk_ids: list[str], acl: ColumnElement[bool]
    ) -> list[Any]:
        if not chunk_ids:
            return []
        ids = [uuid.UUID(cid) for cid in chunk_ids]
        stmt = (
            select(
                Chunk.id,
                Chunk.document_id,
                Chunk.space_id,
                Document.title,
                Document.file_name,
                Chunk.heading_path,
                Chunk.page_start,
                Chunk.page_end,
                Chunk.content,
            )
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.id.in_(ids), acl)
        )
        rows: list[Any] = list((await session.execute(stmt)).all())
        return rows
