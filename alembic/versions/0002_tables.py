"""创建业务表、枚举与索引

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, INET, JSONB, TSVECTOR, UUID

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

visibility_enum = sa.Enum("public", "department", "owner", name="visibility", native_enum=True)
clearance_enum = sa.Enum("public", "internal", "confidential", name="clearance", native_enum=True)
doc_status_enum = sa.Enum(
    "pending",
    "awaiting_review",
    "queued",
    "processing",
    "ready",
    "failed",
    "archived",
    name="doc_status",
    native_enum=True,
)
job_status_enum = sa.Enum(
    "queued", "running", "succeeded", "failed", "cancelled", name="job_status", native_enum=True
)
space_role_enum = sa.Enum("owner", "editor", "viewer", name="space_role", native_enum=True)
chunk_type_enum = sa.Enum("text", "table", "list", "code", name="chunk_type", native_enum=True)
finish_reason_enum = sa.Enum(
    "running", "stop", "no_context", "cancelled", "error", name="finish_reason", native_enum=True
)

ALL_ENUMS = [
    visibility_enum,
    clearance_enum,
    doc_status_enum,
    job_status_enum,
    space_role_enum,
    chunk_type_enum,
    finish_reason_enum,
]


def upgrade() -> None:
    op.create_table(
        "departments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("parent_id", UUID(as_uuid=True), sa.ForeignKey("departments.id")),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "users",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("username", CITEXT(), nullable=False, unique=True),
        sa.Column("email", CITEXT(), nullable=True, unique=True),
        sa.Column("hashed_password", sa.Text(), nullable=False),
        sa.Column("display_name", sa.String(64), nullable=False),
        sa.Column("department_id", UUID(as_uuid=True), sa.ForeignKey("departments.id")),
        sa.Column("max_clearance", clearance_enum, nullable=False),
        sa.Column("is_superuser", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "spaces",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("is_public", sa.Boolean(), nullable=False),
        sa.Column("requires_review", sa.Boolean(), nullable=False),
        sa.Column("embedding_model", sa.String(128), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), nullable=False),
        sa.Column("chunking_config", JSONB(), nullable=True),
        sa.Column("retrieval_config", JSONB(), nullable=True),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "space_members",
        sa.Column(
            "space_id",
            UUID(as_uuid=True),
            sa.ForeignKey("spaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("role", space_role_enum, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "documents",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "space_id",
            UUID(as_uuid=True),
            sa.ForeignKey("spaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("file_name", sa.String(512), nullable=False),
        sa.Column("mime_type", sa.String(128), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("status", doc_status_enum, nullable=False),
        sa.Column("status_error", sa.Text(), nullable=True),
        sa.Column("visibility", visibility_enum, nullable=False),
        sa.Column("department_ids", ARRAY(UUID(as_uuid=True)), nullable=False),
        sa.Column("clearance", clearance_enum, nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("ingest_version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("uploaded_by", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reviewed_by", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("documents_space_status_idx", "documents", ["space_id", "status"])
    op.create_index("documents_space_sha_idx", "documents", ["space_id", "sha256"])

    op.create_table(
        "chunks",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "document_id",
            UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "space_id",
            UUID(as_uuid=True),
            sa.ForeignKey("spaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_type", chunk_type_enum, nullable=False),
        sa.Column("heading_path", ARRAY(sa.Text()), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.CHAR(64), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column(
            "tsv",
            TSVECTOR(),
            sa.Computed("to_tsvector('simple', search_text)", persisted=True),
            nullable=False,
        ),
        sa.Column("embedding", Vector(1024), nullable=False),
        sa.Column("embedding_model", sa.String(128), nullable=False),
        sa.Column("visibility", visibility_enum, nullable=False),
        sa.Column("department_ids", ARRAY(UUID(as_uuid=True)), nullable=False),
        sa.Column("owner_id", UUID(as_uuid=True), nullable=False),
        sa.Column("clearance", clearance_enum, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index(
        "chunks_embedding_idx",
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_with={"m": 16, "ef_construction": 64},
    )
    op.create_index("chunks_tsv_idx", "chunks", ["tsv"], postgresql_using="gin")
    op.create_index("chunks_space_id_idx", "chunks", ["space_id"])
    op.create_index("chunks_document_seq_idx", "chunks", ["document_id", "seq"])
    op.create_index("chunks_owner_id_idx", "chunks", ["owner_id"])
    op.create_index(
        "chunks_department_ids_idx", "chunks", ["department_ids"], postgresql_using="gin"
    )
    op.create_index("chunks_space_clearance_idx", "chunks", ["space_id", "clearance"])

    op.create_table(
        "ingest_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "document_id",
            UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", job_status_enum, nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("max_attempt", sa.Integer(), nullable=False),
        sa.Column("locked_by", sa.String(64), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("progress", JSONB(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ingest_jobs_claim_idx", "ingest_jobs", ["status", "not_before", "created_at"])
    op.create_index(
        "ingest_jobs_active_idx",
        "ingest_jobs",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )

    op.create_table(
        "chat_sessions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("space_ids", ARRAY(UUID(as_uuid=True)), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "chat_turns",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            UUID(as_uuid=True),
            sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("trace_id", sa.String(64), nullable=False),
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("assistant_message", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(16), nullable=False),
        sa.Column("finish_reason", finish_reason_enum, nullable=False),
        sa.Column("retrieval_rounds", sa.Integer(), nullable=False),
        sa.Column("search_queries", ARRAY(sa.Text()), nullable=False),
        sa.Column("retrieved_chunk_ids", ARRAY(UUID(as_uuid=True)), nullable=False),
        sa.Column("citations", JSONB(), nullable=False),
        sa.Column("degraded", ARRAY(sa.Text()), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("first_token_ms", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("feedback", sa.String(8), nullable=True),
        sa.Column("feedback_comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("chat_turns_session_created_idx", "chat_turns", ["session_id", "created_at"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("actor_id", UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(64), nullable=False),
        sa.Column("detail", JSONB(), nullable=False),
        sa.Column("ip", INET(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("audit_logs_created_idx", "audit_logs", ["created_at"])


def downgrade() -> None:
    op.drop_index("audit_logs_created_idx", table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_index("chat_turns_session_created_idx", table_name="chat_turns")
    op.drop_table("chat_turns")
    op.drop_table("chat_sessions")
    op.drop_index("ingest_jobs_active_idx", table_name="ingest_jobs")
    op.drop_index("ingest_jobs_claim_idx", table_name="ingest_jobs")
    op.drop_table("ingest_jobs")
    for index_name in (
        "chunks_space_clearance_idx",
        "chunks_department_ids_idx",
        "chunks_owner_id_idx",
        "chunks_document_seq_idx",
        "chunks_space_id_idx",
        "chunks_tsv_idx",
        "chunks_embedding_idx",
    ):
        op.drop_index(index_name, table_name="chunks")
    op.drop_table("chunks")
    op.drop_index("documents_space_sha_idx", table_name="documents")
    op.drop_index("documents_space_status_idx", table_name="documents")
    op.drop_table("documents")
    op.drop_table("space_members")
    op.drop_table("spaces")
    op.drop_table("users")
    op.drop_table("departments")
    for enum_type in ALL_ENUMS:
        enum_type.drop(op.get_bind(), checkfirst=True)
