"""入库 worker：独立进程，python -m app.ingest.worker。

解析要占 CPU、要加载模型，与 api 分开后互不影响，也方便各自扩容。
"""

import asyncio
import contextlib
import signal
import socket
import uuid

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings, get_settings
from app.core.logging import setup_logging
from app.core.observability import init_langfuse, shutdown_langfuse
from app.db.session import create_engine
from app.ingest import repository
from app.ingest.errors import PermanentIngestError
from app.ingest.pipeline import IngestServices, build_ingest_services, run_pipeline

logger = structlog.get_logger(__name__)

_HEARTBEAT_INTERVAL_S = 60


async def main() -> None:
    settings = get_settings()
    setup_logging()
    init_langfuse(settings)
    services = build_ingest_services(settings)
    stop = asyncio.Event()

    def _on_signal() -> None:
        # 收到信号后不再领取新任务，正在处理的任务继续完成
        stop.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # 非 Unix 平台
            loop.add_signal_handler(sig, _on_signal)

    engine = create_engine(settings)
    logger.info("worker_started", concurrency=settings.ingest.worker_concurrency)
    try:
        await asyncio.gather(
            *(
                job_loop(engine, services, worker_id=i, stop=stop, settings=settings)
                for i in range(settings.ingest.worker_concurrency)
            )
        )
    finally:
        await engine.dispose()
        await services.aclose()
        shutdown_langfuse()
        logger.info("worker_stopped")


async def job_loop(
    engine: AsyncEngine,
    services: IngestServices,
    worker_id: int,
    stop: asyncio.Event,
    settings: Settings,
) -> None:
    worker_name = f"{socket.gethostname()}:{worker_id}"
    while not stop.is_set():
        job = await repository.claim_job(engine, worker_id=worker_name, settings=settings)
        if job is None:
            # 等待轮询间隔，同时能立刻响应退出信号
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=settings.ingest.poll_interval_s)
            continue

        heartbeat_task = asyncio.create_task(_heartbeat_loop(engine, job.id, worker_name, stop))
        try:
            await run_pipeline(engine, services, job)
        except PermanentIngestError as exc:
            logger.warning("ingest_job_permanent_failure", job_id=str(job.id), error=str(exc))
            await repository.fail_job_permanent(engine, job, str(exc))
        except Exception as exc:
            # 兜底：单次失败不能让 worker 退出
            logger.exception("ingest_job_failed", job_id=str(job.id))
            await repository.requeue_or_fail(engine, job, settings=settings, error=str(exc))
        finally:
            heartbeat_task.cancel()


async def _heartbeat_loop(
    engine: AsyncEngine, job_id: uuid.UUID, worker_name: str, stop: asyncio.Event
) -> None:
    while not stop.is_set():
        await asyncio.sleep(_HEARTBEAT_INTERVAL_S)
        await repository.heartbeat(engine, job_id, worker_name)


if __name__ == "__main__":
    asyncio.run(main())
