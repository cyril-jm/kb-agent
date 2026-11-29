"""空间与成员的请求、响应模型。"""

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.enums import SpaceRole


class SpaceCreate(BaseModel):
    slug: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    is_public: bool = False
    requires_review: bool = False


class SpaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    is_public: bool | None = None
    requires_review: bool | None = None
    chunking_config: dict[str, Any] | None = None
    retrieval_config: dict[str, Any] | None = None


class SpaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    description: str
    is_public: bool
    requires_review: bool
    embedding_model: str
    embedding_dim: int
    created_by: uuid.UUID


class MemberAddRequest(BaseModel):
    user_id: uuid.UUID
    role: SpaceRole


class MemberUpdateRequest(BaseModel):
    role: SpaceRole


class MemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    username: str
    display_name: str
    role: SpaceRole
