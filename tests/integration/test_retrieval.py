"""检索的集成测试：权限过滤、降级矩阵、HNSW 与精确结果的召回对比。"""

from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import Chunk
from app.rag.retriever import HybridRetriever, QuerySpec, RetrievalUnavailableError
from tests.fakes import (
    BrokenEmbedder,
    BrokenReranker,
    FakeEmbedder,
    NoopReranker,
)
from tests.integration.helpers import build_corpus

pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture
async def corpus(
    engine: AsyncEngine, db: AsyncSession, demo: dict, tmp_path: Path, settings: Settings
) -> FakeEmbedder:
    return await build_corpus(engine, db, demo, tmp_path, settings)


def _retriever(
    engine: AsyncEngine, embedder: object, reranker: object, settings: Settings
) -> HybridRetriever:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return HybridRetriever(factory, embedder, reranker, settings)  # type: ignore[arg-type]


async def _scope_of(db: AsyncSession, username: str) -> object:
    from app.db.models import User
    from app.services.acl import load_access_scope

    user = (await db.execute(select(User).where(User.username == username))).scalar_one()
    return await load_access_scope(db, user)


async def test_permission_filtering_matrix(
    engine: AsyncEngine, db: AsyncSession, demo: dict, corpus: FakeEmbedder, settings: Settings
) -> None:
    """低权限账号检索时，结果只包含有权分块。"""
    retriever = _retriever(engine, corpus, NoopReranker(), settings)
    spaces = [demo["space:company-policy"], demo["space:rd-docs"], demo["space:finance-internal"]]

    # carol（市场部）：只有公开空间的员工手册
    scope = await _scope_of(db, "carol")
    result = await retriever.search(
        [QuerySpec(text="考勤规定 迟到")], scope, spaces, with_rerank=False
    )
    assert result.hits
    assert {hit.title for hit in result.hits} == {"员工手册"}

    # bob（研发中心）：员工手册 + 运维 FAQ + 自己的笔记，没有预算管理办法
    scope = await _scope_of(db, "bob")
    result = await retriever.search([QuerySpec(text="部署 步骤")], scope, spaces, with_rerank=False)
    titles = {hit.title for hit in result.hits}
    assert "bob 的笔记" in titles
    # 预算管理办法在另一个空间（bob 无权），绝不能出现在结果里
    assert "预算管理办法" not in titles

    # eve（财务部，只能读内部）：看不到密级为秘密的预算管理办法
    scope = await _scope_of(db, "eve")
    result = await retriever.search(
        [QuerySpec(text="预算 编制 审核")], scope, spaces, with_rerank=False
    )
    assert result.hits
    assert all(hit.title != "预算管理办法" for hit in result.hits)

    # alice（财务部主管，可读秘密）：能看到预算管理办法
    scope = await _scope_of(db, "alice")
    result = await retriever.search(
        [QuerySpec(text="预算 编制 审核")], scope, spaces, with_rerank=False
    )
    assert any(hit.title == "预算管理办法" for hit in result.hits)


async def test_low_privilege_returns_k_results(
    engine: AsyncEngine, db: AsyncSession, demo: dict, corpus: FakeEmbedder, settings: Settings
) -> None:
    """可见分块充足时，返回条数等于 k。"""
    retriever = _retriever(engine, corpus, NoopReranker(), settings)
    scope = await _scope_of(db, "carol")
    result = await retriever.search(
        [QuerySpec(text="入职 考勤 打卡")],
        scope,
        [demo["space:company-policy"]],
        top_k=2,
        with_rerank=False,
    )
    assert len(result.hits) == 2


async def test_degraded_rerank_unavailable(
    engine: AsyncEngine, db: AsyncSession, demo: dict, corpus: FakeEmbedder, settings: Settings
) -> None:
    """Rerank 失败：降级为 RRF 排序，不做阈值截断。"""

    class ThrowingReranker:
        name = "throwing"

        async def rerank(self, query: str, documents: list[str]) -> list[float]:
            from app.rag.reranker import RerankUnavailableError

            raise RerankUnavailableError("服务超时")

    retriever = _retriever(engine, corpus, ThrowingReranker(), settings)
    scope = await _scope_of(db, "bob")
    result = await retriever.search(
        [QuerySpec(text="VPN 配置 令牌")], scope, [demo["space:rd-docs"]]
    )
    assert result.hits
    assert "rerank_unavailable" in result.degraded
    assert all(hit.rerank_score is None for hit in result.hits)


async def test_degraded_vector_unavailable(
    engine: AsyncEngine, db: AsyncSession, demo: dict, corpus: FakeEmbedder, settings: Settings
) -> None:
    """查询向量化失败：只走关键词通道。"""
    retriever = _retriever(engine, BrokenEmbedder(), NoopReranker(), settings)
    scope = await _scope_of(db, "bob")
    result = await retriever.search(
        [QuerySpec(text="VPN 配置 令牌")], scope, [demo["space:rd-docs"]], with_rerank=False
    )
    assert result.hits
    assert "vector_unavailable" in result.degraded


async def test_degraded_keyword_skipped(
    engine: AsyncEngine, db: AsyncSession, demo: dict, corpus: FakeEmbedder, settings: Settings
) -> None:
    """查询没有有效词：跳过关键词通道，只走向量通道。"""
    retriever = _retriever(engine, corpus, NoopReranker(), settings)
    scope = await _scope_of(db, "bob")
    result = await retriever.search(
        [QuerySpec(text="？？？！！！")], scope, [demo["space:rd-docs"]], with_rerank=False
    )
    assert "keyword_skipped" in result.degraded
    assert result.hits


async def test_both_channels_fail_raises(
    engine: AsyncEngine, db: AsyncSession, demo: dict, corpus: FakeEmbedder, settings: Settings
) -> None:
    """两路都失败：抛出 RetrievalUnavailable，由问答图兜底。"""
    retriever = _retriever(engine, BrokenEmbedder(), BrokenReranker(), settings)
    scope = await _scope_of(db, "bob")
    try:
        await retriever.search(
            [QuerySpec(text="？？？！！！")], scope, [demo["space:rd-docs"]], with_rerank=False
        )
    except RetrievalUnavailableError:
        return
    raise AssertionError("两路都失败时应抛出 RetrievalUnavailableError")


async def test_hnsw_recall_vs_exact(
    engine: AsyncEngine, db: AsyncSession, demo: dict, corpus: FakeEmbedder, settings: Settings
) -> None:
    """近似索引结果与精确结果相比召回率不低于 0.95（小数据量下两者一致）。"""
    _ = demo
    chunks = (
        await db.execute(
            select(Chunk.id, Chunk.embedding).where(Chunk.document_id.isnot(None)).limit(50)
        )
    ).all()
    assert chunks

    factory = async_sessionmaker(engine, expire_on_commit=False)
    probe_vec = list(chunks[0].embedding)
    async with factory() as session, session.begin():
        from app.db.models.chunk import Chunk as ChunkModel

        distance = ChunkModel.embedding.cosine_distance(probe_vec)
        approx_ids = [
            row[0]
            for row in (
                await session.execute(select(ChunkModel.id).order_by(distance).limit(5))
            ).all()
        ]
        await session.execute(text("SET LOCAL enable_indexscan = off"))
        await session.execute(text("SET LOCAL hnsw.iterative_scan = off"))
        exact_ids = [
            row[0]
            for row in (
                await session.execute(select(ChunkModel.id).order_by(distance).limit(5))
            ).all()
        ]
    overlap = len(set(map(str, approx_ids)) & set(map(str, exact_ids)))
    recall = overlap / max(len(exact_ids), 1)
    assert recall >= 0.95, f"HNSW 召回率 {recall}"
