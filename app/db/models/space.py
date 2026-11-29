"""知识空间与成员。空间成员以联合主键表达，一个用户在一个空间里只有一个角色。"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import VARCHAR, Boolean, DateTime, ForeignKey, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.models.enums import SpaceRole, pg_enum


class Space(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "spaces"

    slug: Mapped[str] = mapped_column(VARCHAR(64), unique=True)
    name: Mapped[str] = mapped_column(VARCHAR(128))
    description: Mapped[str] = mapped_column(Text, default="")
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    requires_review: Mapped[bool] = mapped_column(Boolean, default=False)
    # 创建空间时从全局配置写入；入库与检索时校验一致，防止不同模型的向量混在一起
    embedding_model: Mapped[str] = mapped_column(VARCHAR(128))
    embedding_dim: Mapped[int]
    chunking_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    retrieval_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))


class SpaceMember(Base):
    __tablename__ = "space_members"

    space_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[SpaceRole] = mapped_column(pg_enum(SpaceRole, "space_role"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
