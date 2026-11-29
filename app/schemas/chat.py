"""会话与问答的请求、响应模型。"""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatSessionCreate(BaseModel):
    space_ids: list[uuid.UUID] = Field(min_length=1)
    title: str | None = Field(default=None, max_length=255)


class ChatSessionOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    title: str
    space_ids: list[uuid.UUID]
    created_at: datetime
    last_message_at: datetime


class ChatMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class ChatSessionRename(BaseModel):
    title: str = Field(min_length=1, max_length=255)


class FeedbackRequest(BaseModel):
    score: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=1000)


class ChatTurnOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    session_id: uuid.UUID
    user_message: str
    assistant_message: str
    intent: str
    finish_reason: str
    retrieval_rounds: int
    search_queries: list[str]
    citations: list[dict[str, Any]]
    degraded: list[str]
    latency_ms: int | None
    feedback: str | None
    created_at: datetime
