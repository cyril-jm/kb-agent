"""注册全部 ORM 模型，使 Base.metadata 完整。"""

from app.db.models.audit import AuditLog
from app.db.models.base import Base
from app.db.models.chat import ChatSession, ChatTurn
from app.db.models.chunk import Chunk
from app.db.models.department import Department
from app.db.models.document import Document
from app.db.models.ingest_job import IngestJob
from app.db.models.space import Space, SpaceMember
from app.db.models.user import User

__all__ = [
    "AuditLog",
    "Base",
    "ChatSession",
    "ChatTurn",
    "Chunk",
    "Department",
    "Document",
    "IngestJob",
    "Space",
    "SpaceMember",
    "User",
]
