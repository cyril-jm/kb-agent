"""文档接口：上传、列表、详情、修改、删除、归档、恢复、重新处理、审核、分块、原文件预览。"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import delete, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DbSession, Storage, require_role
from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.db.models import Chunk, Document, IngestJob, Space
from app.db.models.enums import Clearance, DocStatus, JobStatus, SpaceRole, Visibility
from app.rag.acl_predicate import CHUNK_ACL, DOCUMENT_ACL, build_acl_predicate
from app.schemas.document import (
    ChunkResponse,
    DocumentPage,
    DocumentResponse,
    DocumentUpdate,
    RejectRequest,
    UploadResponse,
)
from app.services import documents as document_service
from app.services.acl import AccessScope, SpaceAccess, load_access_scope
from app.services.audit import write_audit

router = APIRouter(tags=["documents"])

# 查看文档列表只需要空间成员身份；上传/修改/删除要求更高角色
ViewerAccess = Annotated[SpaceAccess, Depends(require_role(SpaceRole.VIEWER))]
EditorAccess = Annotated[SpaceAccess, Depends(require_role(SpaceRole.EDITOR))]
OwnerAccess = Annotated[SpaceAccess, Depends(require_role(SpaceRole.OWNER))]


async def _scope_of(session: DbSession, current_user: CurrentUser) -> AccessScope:
    return await load_access_scope(session, current_user)


async def _cancel_active_jobs(session: AsyncSession, document_id: uuid.UUID) -> None:
    await session.execute(
        update(IngestJob)
        .where(
            IngestJob.document_id == document_id,
            IngestJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
        )
        .values(status=JobStatus.CANCELLED, finished_at=datetime.now(UTC))
    )


async def _enqueue(session: AsyncSession, document: Document) -> IngestJob:
    settings = get_settings()
    job = IngestJob(
        document_id=document.id,
        status=JobStatus.QUEUED,
        max_attempt=settings.ingest.max_attempts,
        not_before=datetime.now(UTC),
    )
    session.add(job)
    return job


@router.post("/spaces/{space_id}/documents", status_code=202, response_model=UploadResponse)
async def upload_document(
    access: EditorAccess,
    current_user: CurrentUser,
    session: DbSession,
    storage: Storage,
    file: UploadFile = File(...),
    visibility: Visibility = Form(...),
    clearance: Clearance = Form(Clearance.INTERNAL),
    department_ids: list[uuid.UUID] = Form(default=[]),
    title: str | None = Form(None),
) -> UploadResponse:
    settings = get_settings()
    content, _ext, mime = await document_service.read_and_validate_upload(file, settings)
    sha256 = document_service.compute_sha256(content)

    duplicate = await document_service.check_duplicate(session, access.space_id, sha256)
    if duplicate is not None:
        raise ConflictError(f"重复上传，已存在相同内容的文档：{duplicate.id}")

    if visibility == Visibility.DEPARTMENT:
        await document_service.ensure_departments_exist(session, list(department_ids))

    space = await session.get(Space, access.space_id)
    assert space is not None  # require_role 已确认用户与空间的关系
    storage_key = await storage.save(content, _ext)
    document = Document(
        space_id=space.id,
        title=title or (file.filename or "未命名"),
        file_name=file.filename or "unnamed",
        mime_type=mime,
        storage_key=storage_key,
        sha256=sha256,
        size_bytes=len(content),
        status=DocStatus.AWAITING_REVIEW if space.requires_review else DocStatus.QUEUED,
        visibility=visibility,
        department_ids=list(department_ids),
        clearance=clearance,
        uploaded_by=current_user.id,
    )
    session.add(document)
    await session.flush()
    job: IngestJob | None = None
    if document.status == DocStatus.QUEUED:
        job = await _enqueue(session, document)
    await write_audit(
        session,
        actor_id=current_user.id,
        action="document.upload",
        resource_type="document",
        resource_id=document.id,
        detail={
            "visibility": visibility.value,
            "clearance": clearance.value,
            "department_ids": [str(d) for d in department_ids],
        },
    )
    await session.commit()
    return UploadResponse(document_id=document.id, job_id=job.id if job else None)


@router.get("/spaces/{space_id}/documents", response_model=DocumentPage)
async def list_documents(
    access: ViewerAccess,
    current_user: CurrentUser,
    session: DbSession,
    status: DocStatus | None = Query(None),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(None),
) -> DocumentPage:
    scope = await _scope_of(session, current_user)
    stmt = select(Document).where(Document.space_id == access.space_id)
    if not (scope.principal.is_superuser or access.role == SpaceRole.OWNER):
        stmt = stmt.where(build_acl_predicate(scope, columns=DOCUMENT_ACL))
    if status is not None:
        stmt = stmt.where(Document.status == status)
    else:
        # 默认不含归档
        stmt = stmt.where(Document.status != DocStatus.ARCHIVED)
    if cursor:
        created_at, doc_id = _decode_cursor(cursor)
        stmt = stmt.where(tuple_(Document.created_at, Document.id) < tuple_(created_at, doc_id))
    stmt = stmt.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit + 1)
    result = await session.execute(stmt)
    rows = list(result.scalars())
    next_cursor: str | None = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = _encode_cursor(rows[-1])
    return DocumentPage(
        items=[DocumentResponse.model_validate(d) for d in rows], next_cursor=next_cursor
    )


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    created_str, _, id_str = cursor.partition("|")
    try:
        return datetime.fromisoformat(created_str), uuid.UUID(id_str)
    except ValueError as exc:
        raise BadRequestError("无效的分页游标") from exc


def _encode_cursor(document: Document) -> str:
    return f"{document.created_at.isoformat()}|{document.id}"


@router.get("/documents/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> DocumentResponse:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(session, scope, document_id)
    return DocumentResponse.model_validate(document)


@router.patch("/documents/{document_id}", response_model=DocumentResponse)
async def update_document(
    document_id: uuid.UUID,
    payload: DocumentUpdate,
    current_user: CurrentUser,
    session: DbSession,
) -> DocumentResponse:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(
        session, scope, document_id, min_role=SpaceRole.EDITOR
    )
    permission_changed = any(
        value is not None
        for value in (payload.visibility, payload.clearance, payload.department_ids)
    )
    if permission_changed and payload.visibility == Visibility.DEPARTMENT:
        assert payload.department_ids is not None
        await document_service.ensure_departments_exist(session, payload.department_ids)

    before = {
        "visibility": document.visibility.value,
        "clearance": document.clearance.value,
        "department_ids": [str(d) for d in document.department_ids],
    }
    if payload.title is not None:
        document.title = payload.title
    if payload.visibility is not None:
        document.visibility = payload.visibility
    if payload.clearance is not None:
        document.clearance = payload.clearance
    if payload.department_ids is not None:
        document.department_ids = payload.department_ids
    after = {
        "visibility": document.visibility.value,
        "clearance": document.clearance.value,
        "department_ids": [str(d) for d in document.department_ids],
    }
    if permission_changed:
        # 权限字段同步到分块，与文档在同一个事务里提交
        await document_service.sync_chunk_permissions(session, document)
    await write_audit(
        session,
        actor_id=current_user.id,
        action="document.visibility_change" if permission_changed else "document.update",
        resource_type="document",
        resource_id=document.id,
        detail={"before": before, "after": after, "title_changed": payload.title is not None},
    )
    await session.commit()
    return DocumentResponse.model_validate(document)


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    session: DbSession,
    storage: Storage,
) -> Response:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(
        session, scope, document_id, min_role=SpaceRole.EDITOR
    )
    await document_service.delete_document(session, scope, current_user.id, document, storage)
    return Response(status_code=204)


@router.post("/documents/{document_id}/archive", response_model=DocumentResponse)
async def archive_document(
    document_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> DocumentResponse:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(
        session, scope, document_id, min_role=SpaceRole.EDITOR
    )
    if document.status == DocStatus.ARCHIVED:
        raise BadRequestError("文档已归档")
    # 同一事务里删除分块、取消活动任务、状态置为 archived
    await _cancel_active_jobs(session, document.id)
    await session.execute(delete(Chunk).where(Chunk.document_id == document.id))
    document.status = DocStatus.ARCHIVED
    document.chunk_count = 0
    document.archived_at = datetime.now(UTC)
    await write_audit(
        session,
        actor_id=current_user.id,
        action="document.archive",
        resource_type="document",
        resource_id=document.id,
    )
    await session.commit()
    return DocumentResponse.model_validate(document)


@router.post("/documents/{document_id}/restore", response_model=DocumentResponse)
async def restore_document(
    document_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> DocumentResponse:
    return await _requeue_document(
        document_id,
        current_user,
        session,
        requires_status=DocStatus.ARCHIVED,
        action="document.restore",
    )


@router.post("/documents/{document_id}/reprocess", response_model=DocumentResponse)
async def reprocess_document(
    document_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> DocumentResponse:
    return await _requeue_document(
        document_id, current_user, session, requires_status=None, action="document.reprocess"
    )


async def _requeue_document(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    session: AsyncSession,
    *,
    requires_status: DocStatus | None,
    action: str,
) -> DocumentResponse:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(
        session, scope, document_id, min_role=SpaceRole.EDITOR
    )
    if requires_status is not None and document.status != requires_status:
        raise BadRequestError("文档状态不允许该操作")
    if requires_status is None and document.status not in (DocStatus.READY, DocStatus.FAILED):
        raise BadRequestError("只有 ready 或 failed 的文档可以重新处理")
    await document_service.ensure_no_active_job(session, document.id)

    document.status = DocStatus.QUEUED
    document.status_error = None
    document.archived_at = None
    await _enqueue(session, document)
    await write_audit(
        session,
        actor_id=current_user.id,
        action=action,
        resource_type="document",
        resource_id=document.id,
    )
    await session.commit()
    # updated_at 是 server onupdate 列，UPDATE 后需要显式取回，否则序列化触发异步外 IO
    await session.refresh(document)
    return DocumentResponse.model_validate(document)


@router.post("/documents/{document_id}/submit", response_model=DocumentResponse)
async def submit_document(
    document_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> DocumentResponse:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(
        session, scope, document_id, min_role=SpaceRole.EDITOR
    )
    space = await session.get(Space, document.space_id)
    assert space is not None
    if not space.requires_review:
        raise BadRequestError("该空间未开启审核")
    if document.status != DocStatus.PENDING:
        raise BadRequestError("只有待提交的文档可以提交审核")
    document.status = DocStatus.AWAITING_REVIEW
    await session.commit()
    return DocumentResponse.model_validate(document)


@router.post("/documents/{document_id}/approve", response_model=DocumentResponse)
async def approve_document(
    document_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> DocumentResponse:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(
        session, scope, document_id, min_role=SpaceRole.EDITOR
    )
    if document.status != DocStatus.AWAITING_REVIEW:
        raise BadRequestError("文档不在待审核状态")
    document.status = DocStatus.QUEUED
    document.reviewed_by = current_user.id
    await _enqueue(session, document)
    await write_audit(
        session,
        actor_id=current_user.id,
        action="document.approve",
        resource_type="document",
        resource_id=document.id,
    )
    await session.commit()
    return DocumentResponse.model_validate(document)


@router.post("/documents/{document_id}/reject", response_model=DocumentResponse)
async def reject_document(
    document_id: uuid.UUID,
    payload: RejectRequest,
    current_user: CurrentUser,
    session: DbSession,
) -> DocumentResponse:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(
        session, scope, document_id, min_role=SpaceRole.OWNER
    )
    if document.status != DocStatus.AWAITING_REVIEW:
        raise BadRequestError("文档不在待审核状态")
    document.status = DocStatus.PENDING
    document.status_error = f"审核驳回：{payload.reason}"
    document.reviewed_by = current_user.id
    await write_audit(
        session,
        actor_id=current_user.id,
        action="document.reject",
        resource_type="document",
        resource_id=document.id,
        detail={"reason": payload.reason},
    )
    await session.commit()
    return DocumentResponse.model_validate(document)


@router.get("/documents/{document_id}/chunks", response_model=list[ChunkResponse])
async def list_chunks(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    session: DbSession,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: int | None = Query(None, ge=0),
) -> list[ChunkResponse]:
    scope = await _scope_of(session, current_user)
    document = await document_service.load_document_with_acl(session, scope, document_id)
    stmt = (
        select(Chunk)
        .where(
            Chunk.document_id == document.id,
            build_acl_predicate(scope, columns=CHUNK_ACL),
        )
        .order_by(Chunk.seq)
        .limit(limit)
    )
    if cursor is not None:
        stmt = stmt.where(Chunk.seq > cursor)
    result = await session.execute(stmt)
    return [ChunkResponse.model_validate(chunk) for chunk in result.scalars()]


@router.get("/documents/{document_id}/file")
async def get_document_file(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    session: DbSession,
    storage: Storage,
    download: bool = Query(False, description="true 时以下载附件返回，默认内联预览"),
) -> FileResponse:
    """返回原始文件，供前端带 token 拉取后做在线预览或下载。"""
    scope = await _scope_of(session, current_user)
    # 与文档详情相同的可见性口径：不存在与无权读取统一 404
    document = await document_service.load_document_with_acl(session, scope, document_id)
    path = storage.path_of(document.storage_key)
    if not await asyncio.to_thread(path.is_file):
        raise NotFoundError("原始文件不存在")
    return FileResponse(
        path,
        media_type=document.mime_type,
        filename=document.file_name,
        content_disposition_type="attachment" if download else "inline",
    )


@router.get("/chunks/{chunk_id}", response_model=ChunkResponse)
async def get_chunk(
    chunk_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> ChunkResponse:
    scope = await _scope_of(session, current_user)
    # 不存在与无权读取统一 404，与文档口径一致
    stmt = select(Chunk).where(Chunk.id == chunk_id, build_acl_predicate(scope, columns=CHUNK_ACL))
    chunk = (await session.execute(stmt)).scalars().first()
    if chunk is None:
        raise NotFoundError("分块不存在")
    return ChunkResponse.model_validate(chunk)
