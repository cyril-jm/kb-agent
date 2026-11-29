"""入库任务接口：查看进度、重试失败任务。"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import Document, IngestJob
from app.db.models.enums import DocStatus, JobStatus, SpaceRole
from app.schemas.document import JobResponse
from app.services import documents as document_service
from app.services.acl import load_access_scope

router = APIRouter(prefix="/jobs", tags=["jobs"])

_ROLE_RANK: dict[SpaceRole, int] = {SpaceRole.VIEWER: 0, SpaceRole.EDITOR: 1, SpaceRole.OWNER: 2}


async def _load_visible_job(
    job_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> tuple[IngestJob, Document]:
    job = (await session.execute(select(IngestJob).where(IngestJob.id == job_id))).scalars().first()
    if job is None:
        raise NotFoundError("任务不存在")
    scope = await load_access_scope(session, current_user)
    document = await document_service.load_document_with_acl(session, scope, job.document_id)
    return job, document


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(job_id: uuid.UUID, current_user: CurrentUser, session: DbSession) -> JobResponse:
    job, _document = await _load_visible_job(job_id, current_user, session)
    return JobResponse.model_validate(job)


@router.post("/{job_id}/retry", response_model=JobResponse)
async def retry_job(
    job_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> JobResponse:
    job, document = await _load_visible_job(job_id, current_user, session)
    scope = await load_access_scope(session, current_user)
    role = scope.role_of(document.space_id)
    if role is None or (
        not scope.principal.is_superuser and _ROLE_RANK[role] < _ROLE_RANK[SpaceRole.EDITOR]
    ):
        raise ForbiddenError("需要该空间的 editor 角色")

    if job.status != JobStatus.FAILED:
        raise ConflictError("只有失败的任务可以重试")
    await document_service.ensure_no_active_job(session, document.id)

    job.status = JobStatus.QUEUED
    job.last_error = None
    job.not_before = datetime.now(UTC)
    document.status = DocStatus.QUEUED
    await session.commit()
    return JobResponse.model_validate(job)
