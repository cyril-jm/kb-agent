"""文档、分块、入库任务的请求与响应模型。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.enums import Clearance, DocStatus, JobStatus, Visibility


class UploadResponse(BaseModel):
    document_id: uuid.UUID
    job_id: uuid.UUID | None


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    space_id: uuid.UUID
    title: str
    file_name: str
    mime_type: str
    status: DocStatus
    status_error: str | None
    visibility: Visibility
    department_ids: list[uuid.UUID]
    clearance: Clearance
    page_count: int | None
    chunk_count: int
    ingest_version: int
    size_bytes: int
    uploaded_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    visibility: Visibility | None = None
    clearance: Clearance | None = None
    department_ids: list[uuid.UUID] | None = None


class ChunkResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    seq: int
    content: str
    content_type: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    char_count: int


class RejectRequest(BaseModel):
    reason: str = Field(min_length=1)


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    status: JobStatus
    attempt: int
    max_attempt: int
    progress: dict[str, Any]
    last_error: str | None
    started_at: datetime | None
    finished_at: datetime | None


class CursorPage(BaseModel):
    next_cursor: int | None


class DocumentPage(BaseModel):
    items: list[DocumentResponse]
    next_cursor: str | None
