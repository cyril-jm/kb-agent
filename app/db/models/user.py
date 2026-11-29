"""用户。citext 列大小写不敏感；JWT 里只放 id，角色与部门每次请求重新加载。"""

import uuid

from sqlalchemy import VARCHAR, Boolean, ForeignKey, Text
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.models.enums import Clearance, pg_enum


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    username: Mapped[str] = mapped_column(CITEXT, unique=True)
    email: Mapped[str | None] = mapped_column(CITEXT, unique=True)
    hashed_password: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(VARCHAR(64))
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    max_clearance: Mapped[Clearance] = mapped_column(
        pg_enum(Clearance, "clearance"), default=Clearance.INTERNAL
    )
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
