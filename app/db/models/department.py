"""部门：物化路径 path = 祖先与自身 id 依次用 / 连接，如 /a1/b2/c3/。"""

import uuid

from sqlalchemy import VARCHAR, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Department(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "departments"

    code: Mapped[str] = mapped_column(VARCHAR(64), unique=True)
    name: Mapped[str] = mapped_column(VARCHAR(128))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    path: Mapped[str] = mapped_column(Text)
