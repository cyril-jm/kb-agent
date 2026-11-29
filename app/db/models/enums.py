"""业务枚举。PostgreSQL 原生枚举按定义顺序比较，clearance 的顺序即密级高低。"""

import enum

from sqlalchemy import Enum as SAEnum


class Visibility(enum.StrEnum):
    PUBLIC = "public"
    DEPARTMENT = "department"
    OWNER = "owner"


class Clearance(enum.StrEnum):
    # 定义顺序即密级高低：public < internal < confidential，权限谓词依赖此顺序
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"


class DocStatus(enum.StrEnum):
    PENDING = "pending"
    AWAITING_REVIEW = "awaiting_review"
    QUEUED = "queued"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    ARCHIVED = "archived"


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SpaceRole(enum.StrEnum):
    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"


class ChunkType(enum.StrEnum):
    TEXT = "text"
    TABLE = "table"
    LIST = "list"
    CODE = "code"


class FinishReason(enum.StrEnum):
    RUNNING = "running"
    STOP = "stop"
    NO_CONTEXT = "no_context"
    CANCELLED = "cancelled"
    ERROR = "error"


def pg_enum(enum_cls: type[enum.StrEnum], name: str) -> SAEnum:
    # SQLAlchemy 默认持久化枚举的 name（大写），这里改为持久化 value（小写）
    return SAEnum(
        enum_cls, name=name, native_enum=True, values_callable=lambda e: [m.value for m in e]
    )
