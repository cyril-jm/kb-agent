"""文档业务逻辑：上传校验、可见性判定、权限变更同步、归档与恢复。"""

import hashlib
import uuid
from pathlib import Path
from typing import Protocol

import filetype
import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
)
from app.db.models import Department, Document, IngestJob
from app.db.models.enums import DocStatus, JobStatus, SpaceRole
from app.rag.acl_predicate import DOCUMENT_ACL, build_acl_predicate
from app.services.acl import AccessScope
from app.services.audit import write_audit
from app.services.storage import ObjectStorage

logger = structlog.get_logger(__name__)

_UPLOAD_CHUNK_SIZE = 1024 * 1024


class UploadedFile(Protocol):
    """上传文件的窄接口，服务层不依赖具体 Web 框架的类型。"""

    filename: str | None

    async def read(self, size: int = -1) -> bytes: ...


# 旧版 Office 二进制格式不支持，扩展名白名单同时就是提示口径
ALLOWED_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".html": "text/html",
    ".htm": "text/html",
    ".md": "text/markdown",
    ".txt": "text/plain",
}

# filetype 识别不了文本格式，这些格式用扩展名 + 内容可解码性判断
TEXT_EXTENSIONS = frozenset({".md", ".txt", ".html", ".htm"})


async def read_and_validate_upload(
    file: UploadedFile, settings: Settings
) -> tuple[bytes, str, str]:
    """流式读取上传内容：大小上限、扩展名白名单、内容探测、增量哈希。

    返回 (内容字节, 扩展名, MIME 类型)。
    """
    original_name = file.filename or "unnamed"
    ext = Path(original_name).suffix.lower()
    mime = ALLOWED_EXTENSIONS.get(ext)
    if mime is None:
        raise UnsupportedMediaTypeError(
            f"不支持的文件类型 {ext or '(无扩展名)'}，旧版 Office 请另存为新格式"
        )

    max_bytes = settings.storage.max_upload_mb * 1024 * 1024
    sha = hashlib.sha256()
    header = b""
    size = 0
    chunks: list[bytes] = []
    first = True
    while chunk := await file.read(_UPLOAD_CHUNK_SIZE):
        size += len(chunk)
        if size > max_bytes:
            raise PayloadTooLargeError(f"文件超过 {settings.storage.max_upload_mb} MB 上限")
        if first:
            header = chunk[:261]
            first = False
        sha.update(chunk)
        chunks.append(chunk)
    if size == 0:
        raise BadRequestError("文件为空")

    _sniff_or_reject(header, ext, mime)
    content = b"".join(chunks)
    _ = sha  # 哈希由调用方另行计算：这里只做校验
    return content, ext, mime


def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _sniff_or_reject(header: bytes, ext: str, mime: str) -> None:
    if ext in TEXT_EXTENSIONS:
        # 文本格式：不允许出现空字节，且必须可按 UTF-8 解码
        if b"\x00" in header:
            raise UnsupportedMediaTypeError("扩展名与文件内容不一致")
        # 探测缓冲按固定字节数截断，尾部可能切开多字节字符，裁掉后重试
        for candidate in (header, header[:-3], header[:-2], header[:-1]):
            try:
                candidate.decode("utf-8")
                return
            except UnicodeDecodeError:
                continue
        raise UnsupportedMediaTypeError("扩展名与文件内容不一致")
    detected = filetype.guess(header)
    if detected is None:
        raise UnsupportedMediaTypeError("无法识别文件内容")
    detected_mime = detected.mime
    # OpenXML 三件套本质是 zip，识别为 zip 时按扩展名放行
    if detected_mime != mime and not (
        detected_mime == "application/zip" and ext in {".docx", ".pptx", ".xlsx"}
    ):
        raise UnsupportedMediaTypeError("扩展名与文件内容不一致")


async def ensure_no_active_job(session: AsyncSession, document_id: uuid.UUID) -> None:
    result = await session.execute(
        select(IngestJob.id).where(
            IngestJob.document_id == document_id,
            IngestJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
        )
    )
    if result.first() is not None:
        raise ConflictError("该文档已有进行中的入库任务")


async def load_document_with_acl(
    session: AsyncSession,
    scope: AccessScope,
    document_id: uuid.UUID,
    *,
    min_role: SpaceRole | None = None,
) -> Document:
    """按可见性规则加载文档。不存在与无权读取统一返回 404，避免接口成为探测工具。"""
    document = await session.get(Document, document_id)
    if document is None:
        raise NotFoundError("文档不存在")
    role = scope.role_of(document.space_id)
    if role is None:
        raise NotFoundError("文档不存在")

    is_owner = scope.principal.is_superuser or role == SpaceRole.OWNER
    if min_role is not None and not is_owner:
        ranks = {SpaceRole.VIEWER: 0, SpaceRole.EDITOR: 1, SpaceRole.OWNER: 2}
        if ranks[role] < ranks[min_role]:
            raise ForbiddenError(f"需要该空间的 {min_role.value} 角色")
    if not is_owner:
        visible = await session.execute(
            select(Document.id).where(
                Document.id == document.id, build_acl_predicate(scope, columns=DOCUMENT_ACL)
            )
        )
        if visible.scalar_one_or_none() is None:
            raise NotFoundError("文档不存在")
    return document


async def sync_chunk_permissions(session: AsyncSession, document: Document) -> None:
    """权限字段变更时，同一事务里同步到分块行；不重算向量。"""
    from app.db.models import Chunk

    await session.execute(
        update(Chunk)
        .where(Chunk.document_id == document.id)
        .values(
            visibility=document.visibility,
            department_ids=list(document.department_ids),
            clearance=document.clearance,
        )
    )


async def check_duplicate(
    session: AsyncSession, space_id: uuid.UUID, sha256: str
) -> Document | None:
    result = await session.execute(
        select(Document).where(
            Document.space_id == space_id,
            Document.sha256 == sha256,
            Document.status != DocStatus.ARCHIVED,
        )
    )
    return result.scalars().first()


async def ensure_departments_exist(session: AsyncSession, department_ids: list[uuid.UUID]) -> None:
    if not department_ids:
        raise BadRequestError("部门可见性必须至少指定一个部门")
    result = await session.execute(select(Department.id).where(Department.id.in_(department_ids)))
    found = set(result.scalars().all())
    missing = set(department_ids) - found
    if missing:
        raise BadRequestError(f"部门不存在：{', '.join(str(mid) for mid in missing)}")


async def delete_document(
    session: AsyncSession,
    scope: AccessScope,
    actor_id: uuid.UUID,
    document: Document,
    storage: ObjectStorage,
) -> None:
    await ensure_no_active_job(session, document.id)
    await write_audit(
        session,
        actor_id=actor_id,
        action="document.delete",
        resource_type="document",
        resource_id=document.id,
        detail={"title": document.title},
    )
    await session.delete(document)
    await session.commit()
    # 先删库后删文件；删除失败只记日志，孤儿文件由对账脚本清理
    try:
        await storage.delete(document.storage_key)
    except OSError:
        logger.warning("raw_file_delete_failed", storage_key=document.storage_key)
    _ = scope
