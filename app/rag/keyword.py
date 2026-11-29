"""关键词通道：应用侧分词写入的 tsvector + websearch_to_tsquery OR 查询。

词与词之间用 or 连接：查询里只要有一个词在相关文档里没出现，AND 就会整篇排除。
"""

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.chunk import Chunk
from app.rag.vector import ChannelHit


class PgFtsKeywordSearch:
    """默认实现。升级 pg_search 等方案时新增一个实现即可，融合与重排不用改。"""

    async def search(
        self,
        session: AsyncSession,
        tokens: list[str],
        acl: ColumnElement[bool],
        k: int,
    ) -> list[ChannelHit]:
        if not tokens:
            return []
        # 分词结果已被 tokenize 过滤为 [\w-]+ 的小写词，交给 websearch_to_tsquery 解析
        or_query = " or ".join(tokens)
        tsquery = func.websearch_to_tsquery("simple", or_query)
        score = func.ts_rank_cd(Chunk.tsv, tsquery, 32).label("score")
        stmt = (
            select(Chunk.id, score)
            .where(Chunk.tsv.op("@@")(tsquery), acl)
            .order_by(score.desc())
            .limit(k)
        )
        rows = (await session.execute(stmt)).all()
        return [ChannelHit(chunk_id=str(row[0]), rank=i + 1) for i, row in enumerate(rows)]
