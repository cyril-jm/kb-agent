"""入库任务的数据访问：领取（SKIP LOCKED）、心跳、重试、版本化切换。

所有能一次改变"在线分块版本"的操作都收在这里；解析与向量化在事务外完成，
最后用一个短事务整体切换，重建期间文档始终可检索。
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import Chunk, Document, IngestJob
from app.db.models.enums import DocStatus, JobStatus

CLAIM_SQL = text(
    """
    UPDATE ingest_jobs j
    SET status = CAST(:running AS job_status), attempt = j.attempt + 1,
        locked_by = :worker_id, locked_at = now(), started_at = now(),
        progress = '{}'::jsonb
    WHERE j.id = (
        SELECT id FROM ingest_jobs
        WHERE (status = CAST(:queued AS job_status) AND not_before <= now())
           OR (status = CAST(:running AS job_status)
               AND locked_at < now() - make_interval(secs => :stale_seconds))
        ORDER BY created_at
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    RETURNING id, document_id, attempt, max_attempt, locked_by
    """
)

CLAIM_DOC_STATUS_SQL = text(
    "UPDATE documents SET status = CAST(:processing AS doc_status), updated_at = now()"
    " WHERE id = :document_id"
)


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    document_id: uuid.UUID
    attempt: int
    max_attempt: int
    locked_by: str


async def claim_job(engine: AsyncEngine, worker_id: str, settings: Settings) -> ClaimedJob | None:
    """多 worker 并发安全：各自锁不同的行，互不等待，也不会领到同一个任务。"""
    async with engine.begin() as conn:
        row = (
            (
                await conn.execute(
                    CLAIM_SQL,
                    {
                        "running": JobStatus.RUNNING.value,
                        "queued": JobStatus.QUEUED.value,
                        "worker_id": worker_id,
                        "stale_seconds": settings.ingest.stale_seconds,
                    },
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        await conn.execute(
            CLAIM_DOC_STATUS_SQL,
            {"processing": DocStatus.PROCESSING.value, "document_id": row["document_id"]},
        )
        return ClaimedJob(
            id=row["id"],
            document_id=row["document_id"],
            attempt=row["attempt"],
            max_attempt=row["max_attempt"],
            locked_by=row["locked_by"],
        )


async def heartbeat(engine: AsyncEngine, job_id: uuid.UUID, worker_id: str) -> None:
    """续锁：正常执行中的长任务不会被僵死接管误抢。"""
    async with engine.begin() as conn:
        await conn.execute(
            update(IngestJob)
            .where(
                IngestJob.id == job_id,
                IngestJob.locked_by == worker_id,
                IngestJob.status == JobStatus.RUNNING,
            )
            .values(locked_at=func.now())
        )


async def update_progress(
    session_factory: async_sessionmaker[AsyncSession],
    job_id: uuid.UUID,
    stage: str,
    *,
    done: int | None = None,
    total: int | None = None,
) -> None:
    progress: dict[str, Any] = {"stage": stage}
    if done is not None:
        progress["done"] = done
    if total is not None:
        progress["total"] = total
    async with session_factory() as session:
        await session.execute(
            update(IngestJob).where(IngestJob.id == job_id).values(progress=progress)
        )
        await session.commit()


async def requeue_or_fail(
    engine: AsyncEngine, job: ClaimedJob, settings: Settings, error: str
) -> None:
    """失败时未达重试上限则延迟重投；否则置为 failed（相当于死信，可手动重放）。"""
    now = datetime.now(UTC)
    async with engine.begin() as conn:
        if job.attempt < job.max_attempt:
            delay_s = 30 * (2 ** (job.attempt - 1))
            not_before = now + timedelta(seconds=delay_s)
            await conn.execute(
                text(
                    "UPDATE ingest_jobs SET status = CAST(:queued AS job_status),"
                    " locked_by = NULL, locked_at = NULL, not_before = :not_before,"
                    " last_error = :error WHERE id = :job_id"
                    " AND locked_by = :worker_id AND status = CAST(:running AS job_status)"
                ),
                {
                    "queued": JobStatus.QUEUED.value,
                    "running": JobStatus.RUNNING.value,
                    "not_before": not_before,
                    "error": error,
                    "job_id": job.id,
                    "worker_id": job.locked_by,
                },
            )
            await conn.execute(
                text(
                    "UPDATE documents SET status = CAST(:queued AS doc_status),"
                    " status_error = :error WHERE id = :document_id"
                ),
                {
                    "queued": DocStatus.QUEUED.value,
                    "error": error,
                    "document_id": job.document_id,
                },
            )
        else:
            await conn.execute(
                text(
                    "UPDATE ingest_jobs SET status = CAST(:failed AS job_status),"
                    " finished_at = now(), last_error = :error WHERE id = :job_id"
                    " AND locked_by = :worker_id AND status = CAST(:running AS job_status)"
                ),
                {
                    "failed": JobStatus.FAILED.value,
                    "running": JobStatus.RUNNING.value,
                    "error": error,
                    "job_id": job.id,
                    "worker_id": job.locked_by,
                },
            )
            await conn.execute(
                text(
                    "UPDATE documents SET status = CAST(:failed AS doc_status),"
                    " status_error = :error WHERE id = :document_id"
                ),
                {"failed": DocStatus.FAILED.value, "error": error, "document_id": job.document_id},
            )


async def fail_job_permanent(engine: AsyncEngine, job: ClaimedJob, error: str) -> None:
    """不可重试的失败（如模型不一致、超过页数上限）：直接置为 failed。"""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE ingest_jobs SET status = CAST(:failed AS job_status),"
                " finished_at = now(), last_error = :error WHERE id = :job_id"
            ),
            {"failed": JobStatus.FAILED.value, "error": error, "job_id": job.id},
        )
        await conn.execute(
            text(
                "UPDATE documents SET status = CAST(:failed AS doc_status),"
                " status_error = :error WHERE id = :document_id"
            ),
            {"failed": DocStatus.FAILED.value, "error": error, "document_id": job.document_id},
        )


async def load_document_for_ingest(
    session: AsyncSession, document_id: uuid.UUID
) -> Document | None:
    return await session.get(Document, document_id)


async def old_embeddings(
    session: AsyncSession, document_id: uuid.UUID, version: int
) -> dict[str, list[float]]:
    result = await session.execute(
        select(Chunk.content_hash, Chunk.embedding).where(
            Chunk.document_id == document_id, Chunk.version == version
        )
    )
    return {content_hash: list(embedding) for content_hash, embedding in result.all()}


async def switch_version(
    session: AsyncSession,
    *,
    job_id: uuid.UUID,
    document_id: uuid.UUID,
    new_version: int,
    base_version: int,
    chunks: list[Chunk],
    page_count: int,
    merged_content_hash: str,
    warnings: list[str],
) -> bool:
    """单事务切换：写新块、删旧块、文档置为 ready。

    带乐观锁：版本号被别的 worker 抢先推进时影响行数为 0，整体回滚并放弃本轮。
    返回 False 表示任务已不归本 worker（被取消或接管），需要放弃。
    """
    job = (
        await session.execute(select(IngestJob).where(IngestJob.id == job_id).with_for_update())
    ).scalar_one()
    if job.status != JobStatus.RUNNING:
        return False

    session.add_all(chunks)
    await session.execute(
        delete(Chunk).where(Chunk.document_id == document_id, Chunk.version != new_version)
    )
    result = await session.execute(
        update(Document)
        .where(Document.id == document_id, Document.ingest_version == base_version)
        .values(
            status=DocStatus.READY,
            ingest_version=new_version,
            chunk_count=len(chunks),
            page_count=page_count,
            content_hash=merged_content_hash,
            status_error=None,
        )
    )
    # UPDATE 的执行结果是 CursorResult，携带 rowcount
    cursor_result = cast("CursorResult[Any]", result)
    if cursor_result.rowcount == 0:
        await session.rollback()
        return False
    await session.execute(
        update(IngestJob)
        .where(IngestJob.id == job_id)
        .values(
            status=JobStatus.SUCCEEDED,
            finished_at=func.now(),
            progress={"stage": "done", "chunks": len(chunks)},
            last_error=None,
        )
    )
    await session.commit()
    _ = warnings
    return True


async def cancel_active_jobs(engine: AsyncEngine, document_id: uuid.UUID) -> None:
    """文档被删除或归档时，活动任务置为 cancelled。"""
    async with engine.begin() as conn:
        await conn.execute(
            update(IngestJob)
            .where(
                IngestJob.document_id == document_id,
                IngestJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            )
            .values(status=JobStatus.CANCELLED, finished_at=func.now())
        )
