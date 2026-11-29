"""分块：检索单元、引用单元、权限过滤单元。权限字段冗余到行上，谓词不依赖与 documents 的连接。"""

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import CHAR, VARCHAR, Computed, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.base import Base, UUIDPrimaryKeyMixin
from app.db.models.enums import ChunkType, Clearance, Visibility, pg_enum

# 与建表时的 vector(1024) 一致；EMBEDDING__DIM 改动需要迁移
EMBEDDING_DIM = 1024


class Chunk(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "chunks"
    __table_args__ = (
        Index(
            "chunks_embedding_idx",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
        Index("chunks_tsv_idx", "tsv", postgresql_using="gin"),
        Index("chunks_space_id_idx", "space_id"),
        Index("chunks_document_seq_idx", "document_id", "seq"),
        Index("chunks_owner_id_idx", "owner_id"),
        Index("chunks_department_ids_idx", "department_ids", postgresql_using="gin"),
        Index("chunks_space_clearance_idx", "space_id", "clearance"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    # 冗余列，按空间过滤用
    space_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("spaces.id", ondelete="CASCADE"))
    version: Mapped[int]
    seq: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    content_type: Mapped[ChunkType] = mapped_column(pg_enum(ChunkType, "chunk_type"))
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    page_start: Mapped[int | None]
    page_end: Mapped[int | None]
    char_count: Mapped[int]
    # 对"标题前缀 + 正文"取哈希，是向量复用的依据
    content_hash: Mapped[str] = mapped_column(CHAR(64))
    # jieba 分词结果，用空格连接；tsv 是存储生成列
    search_text: Mapped[str] = mapped_column(Text)
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple', search_text)", persisted=True)
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    embedding_model: Mapped[str] = mapped_column(VARCHAR(128))
    # 以下四列是权限冗余，与 documents 同步
    visibility: Mapped[Visibility] = mapped_column(pg_enum(Visibility, "visibility"))
    department_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)))
    owner_id: Mapped[uuid.UUID]
    clearance: Mapped[Clearance] = mapped_column(pg_enum(Clearance, "clearance"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
