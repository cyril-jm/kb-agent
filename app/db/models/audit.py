"""审计日志。权限相关的变更全部留痕，问答类日志不记问题内容。"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import VARCHAR, BigInteger, DateTime, Index, func
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("audit_logs_created_idx", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(VARCHAR(64))
    resource_type: Mapped[str] = mapped_column(VARCHAR(64))
    resource_id: Mapped[str] = mapped_column(VARCHAR(64))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    ip: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
