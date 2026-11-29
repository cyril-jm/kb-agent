"""会话与轮次业务表。图运行状态由 LangGraph 检查点保存，这里只存展示、审计和评测字段。"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import VARCHAR, DateTime, ForeignKey, Index, Integer, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, UUIDPrimaryKeyMixin
from app.db.models.enums import FinishReason, pg_enum


class ChatSession(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "chat_sessions"

    # 同时作为 LangGraph 的 thread_id
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(VARCHAR(255))
    # 本会话允许检索的空间范围
    space_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChatTurn(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "chat_turns"
    __table_args__ = (Index("chat_turns_session_created_idx", "session_id", "created_at"),)

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE")
    )
    trace_id: Mapped[str] = mapped_column(VARCHAR(64))
    user_message: Mapped[str] = mapped_column(Text)
    assistant_message: Mapped[str] = mapped_column(Text)
    intent: Mapped[str] = mapped_column(VARCHAR(16))
    finish_reason: Mapped[FinishReason] = mapped_column(pg_enum(FinishReason, "finish_reason"))
    retrieval_rounds: Mapped[int] = mapped_column(Integer)
    search_queries: Mapped[list[str]] = mapped_column(ARRAY(Text))
    retrieved_chunk_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    degraded: Mapped[list[str]] = mapped_column(ARRAY(Text))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    first_token_ms: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    feedback: Mapped[str | None] = mapped_column(VARCHAR(8))
    feedback_comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
