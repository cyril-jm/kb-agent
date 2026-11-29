"""检索调试接口：查看两路排名、融合分、重排分、降级标记与耗时。"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbSession, get_retriever
from app.core.exceptions import ForbiddenError, ServiceUnavailableError
from app.db.models.enums import SpaceRole
from app.rag.retriever import (
    HybridRetriever,
    QuerySpec,
    RetrievalResult,
    RetrievalUnavailableError,
)
from app.services.acl import load_access_scope

router = APIRouter(prefix="/retrieval", tags=["retrieval"])

RetrieverDep = Annotated[HybridRetriever, Depends(get_retriever)]


class SearchRequest(BaseModel):
    space_ids: list[uuid.UUID] = Field(min_length=1)
    query: str = Field(min_length=1, max_length=512)
    top_k: int | None = Field(default=None, ge=1, le=50)
    with_rerank: bool = True
    # 仅 owner 与超管可用：附带 EXPLAIN 输出确认执行方式
    explain: bool = False


class HitOut(BaseModel):
    index: int
    chunk_id: str
    document_id: str
    title: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    vector_rank: int | None
    keyword_rank: int | None
    rrf_score: float
    rerank_score: float | None


class SearchResponse(BaseModel):
    hits: list[HitOut]
    degraded: list[str]
    timings: dict[str, float]
    explain: list[str] | None = None


@router.post("/search", response_model=SearchResponse)
async def search(
    payload: SearchRequest, current_user: CurrentUser, session: DbSession, retriever: RetrieverDep
) -> SearchResponse:
    scope = await load_access_scope(session, current_user)
    for space_id in payload.space_ids:
        if scope.role_of(space_id) is None:
            raise ForbiddenError("没有该空间的访问权")
    if payload.explain:
        is_superuser = scope.principal.is_superuser
        if not is_superuser and any(
            scope.role_of(space_id) != SpaceRole.OWNER for space_id in payload.space_ids
        ):
            raise ForbiddenError("explain 仅空间 owner 或超管可用")

    try:
        result: RetrievalResult = await retriever.search(
            [QuerySpec(text=payload.query)],
            scope,
            payload.space_ids,
            top_k=payload.top_k,
            with_rerank=payload.with_rerank,
        )
    except RetrievalUnavailableError as exc:
        raise ServiceUnavailableError(str(exc)) from exc

    hits = [
        HitOut(
            index=i + 1,
            chunk_id=hit.chunk_id,
            document_id=hit.document_id,
            title=hit.title,
            heading_path=hit.heading_path,
            page_start=hit.page_start,
            page_end=hit.page_end,
            vector_rank=hit.vector_rank,
            keyword_rank=hit.keyword_rank,
            rrf_score=hit.rrf_score,
            rerank_score=hit.rerank_score,
        )
        for i, hit in enumerate(result.hits)
    ]
    explain = None
    if payload.explain:
        explain = await retriever.explain(payload.query, scope, payload.space_ids)
    return SearchResponse(
        hits=hits, degraded=result.degraded, timings=result.timings, explain=explain
    )
