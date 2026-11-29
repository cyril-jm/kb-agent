"""入库任务表，同时是队列。同一文档同时最多一个活动任务（唯一部分索引保证）。"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import VARCHAR, DateTime, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.models.enums import JobStatus, pg_enum


class IngestJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "ingest_jobs"
    __table_args__ = (
        Index("ingest_jobs_claim_idx", "status", "not_before", "created_at"),
        # 唯一部分索引：同一文档同时只有一个 queued/running 的任务
        Index(
            "ingest_jobs_active_idx",
            "document_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    status: Mapped[JobStatus] = mapped_column(pg_enum(JobStatus, "job_status"))
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    max_attempt: Mapped[int] = mapped_column(Integer, default=3)
    locked_by: Mapped[str | None] = mapped_column(VARCHAR(64))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    not_before: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    progress: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    last_error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
