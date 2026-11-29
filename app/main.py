"""FastAPI 装配：lifespan、路由、异常处理器、中间件。"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import Scope

from app.api.v1 import health
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.container import attach_graph
from app.core.exceptions import AppError
from app.core.logging import setup_logging
from app.core.observability import init_langfuse, shutdown_langfuse
from app.db.session import create_engine, create_session_factory
from app.services.storage import LocalStorage

logger = structlog.get_logger(__name__)


def _psycopg_dsn(url: str) -> str:
    # SQLAlchemy 风格的 URL 转成 psycopg 直连串
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    setup_logging()
    init_langfuse(settings)
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.storage = LocalStorage(settings.storage.raw_dir)

    from app.core.container import Services
    from app.llm.factory import build_llm
    from app.rag.embedder import OpenAICompatibleEmbedder
    from app.rag.reranker import HttpReranker, OrderPreservingReranker
    from app.rag.retriever import HybridRetriever

    embedder = OpenAICompatibleEmbedder(settings)
    reranker: HttpReranker | OrderPreservingReranker = (
        HttpReranker(settings)
        if settings.rerank.provider != "none" and settings.rerank.api_key
        else OrderPreservingReranker()
    )
    services = Services(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        retriever=HybridRetriever(session_factory, embedder, reranker, settings),
        llm=build_llm(settings),
    )
    app.state.embedder_client = embedder
    app.state.reranker_client = reranker

    # LangGraph 检查点：api 启动时 setup 一次（幂等建表）
    pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]] = AsyncConnectionPool(
        conninfo=_psycopg_dsn(settings.database.url),
        max_size=10,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True)
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()
    attach_graph(services, checkpointer)
    app.state.services = services
    app.state.pool = pool

    logger.info("app_started", app=settings.app.name)
    yield
    await pool.close()
    if isinstance(embedder, OpenAICompatibleEmbedder):
        await embedder.aclose()
    if isinstance(reranker, HttpReranker):
        await reranker.aclose()
    await engine.dispose()
    # 后台批量发送的最后一批追踪事件要在退出前刷出去
    shutdown_langfuse()
    logger.info("app_stopped")


class SPAStaticFiles(StaticFiles):
    """history 模式的路由（如 /documents）刷新时返回 index.html 而不是 404。

    Starlette 的 StaticFiles 找不到文件时是 raise HTTPException(404) 而不是
    返回 404 响应，所以要捕获异常再回退；API 与文档路径不回退，保持真实 404。
    """

    _NON_PAGE_PREFIXES = ("api/", "docs", "openapi.json", "redoc", "healthz")

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and not path.startswith(self._NON_PAGE_PREFIXES):
                return await super().get_response("index.html", scope)
            raise


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    app = FastAPI(
        title=settings.app.name,
        lifespan=lifespan,
        docs_url="/docs" if settings.app.docs_enabled else None,
        openapi_url="/openapi.json" if settings.app.docs_enabled else None,
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.app.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(api_router)

    # 前端构建产物（web/，Vite 项目，npm run build 生成 dist）。
    # 挂载在最后，已注册的 API 与 docs 路由优先匹配；SPA 路由 404 时回退 index.html。
    web_dist = Path(__file__).resolve().parent.parent / "web" / "dist"
    if web_dist.is_dir():
        app.mount("/", SPAStaticFiles(directory=web_dist, html=True), name="web")

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        request.state.request_id = request_id
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            response = await call_next(request)
        finally:
            structlog.contextvars.unbind_contextvars("request_id")
        response.headers["X-Request-Id"] = request_id
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "")
        logger.warning(
            "app_error",
            code=exc.code,
            status=exc.status_code,
            message=exc.message,
            request_id=request_id,
        )
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload(request_id))

    return app


app = create_app()
