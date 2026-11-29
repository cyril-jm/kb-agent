"""文档。可见性与密级在上传时显式指定；ingest_version 是当前在线分块的版本号。"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CHAR,
    VARCHAR,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.models.enums import Clearance, DocStatus, Visibility, pg_enum


class Document(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("documents_space_status_idx", "space_id", "status"),
        Index("documents_space_sha_idx", "space_id", "sha256"),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("spaces.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(VARCHAR(512))
    file_name: Mapped[str] = mapped_column(VARCHAR(512))
    mime_type: Mapped[str] = mapped_column(VARCHAR(128))
    # 存储键用 uuid 命名，不含任何用户输入
    storage_key: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[DocStatus] = mapped_column(pg_enum(DocStatus, "doc_status"))
    status_error: Mapped[str | None] = mapped_column(Text)
    # 上传时必须显式指定，不设默认值
    visibility: Mapped[Visibility] = mapped_column(pg_enum(Visibility, "visibility"))
    department_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    clearance: Mapped[Clearance] = mapped_column(
        pg_enum(Clearance, "clearance"), default=Clearance.INTERNAL
    )
    page_count: Mapped[int | None]
    chunk_count: Mapped[int] = mapped_column(default=0)
    ingest_version: Mapped[int] = mapped_column(default=0)
    content_hash: Mapped[str | None] = mapped_column(VARCHAR(64))
    uploaded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
