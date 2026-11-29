"""向量通道：pgvector HNSW + 迭代扫描做权限预过滤。

SET LOCAL 必须在事务内执行，只影响当前事务，连接归还后自动失效。
"""

from dataclasses import dataclass

from sqlalchemy import ColumnElement, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models.chunk import Chunk


@dataclass(frozen=True)
class ChannelHit:
    """一路召回的结果：只有 chunk_id 与名次。"""

    chunk_id: str
    rank: int


class VectorSearch:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def search(
        self,
        session: AsyncSession,
        query_vec: list[float],
        acl: ColumnElement[bool],
        k: int,
    ) -> list[ChannelHit]:
        await self._apply_scan_options(session)
        distance = Chunk.embedding.cosine_distance(query_vec)
        stmt = (
            select(Chunk.id, (1 - distance).label("similarity"))
            .where(acl)
            .order_by(distance)
            .limit(k)
        )
        rows = (await session.execute(stmt)).all()
        return [ChannelHit(chunk_id=str(row[0]), rank=i + 1) for i, row in enumerate(rows)]

    async def _apply_scan_options(self, session: AsyncSession) -> None:
        """必须在事务内调用；参数来自配置（整数），无注入面。"""
        retrieval = self._settings.retrieval
        if retrieval.iterative_scan:
            # relaxed_order 返回的结果可能略微失序，调用方外层按相似度重排一次
            await session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
        await session.execute(text(f"SET LOCAL hnsw.ef_search = {int(retrieval.ef_search)}"))
        await session.execute(
            text(f"SET LOCAL hnsw.max_scan_tuples = {int(retrieval.max_scan_tuples)}")
        )
