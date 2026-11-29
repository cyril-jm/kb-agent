"""集成测试夹具：testcontainers 启动 pgvector 容器，跑 Alembic 迁移。"""

import os
import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
from alembic.config import Config
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.core.config import DatabaseSettings, Settings, get_settings
from app.main import create_app
from app.services.demo_seed import DEMO_PASSWORD, seed_demo

PG_IMAGE = "pgvector/pgvector:0.8.7-pg17"

TABLES = (
    "audit_logs, chat_turns, chat_sessions, ingest_jobs, chunks, documents,"
    " space_members, spaces, users, departments"
)


@pytest.fixture(scope="session")
def pg_url() -> Iterator[str]:
    with PostgresContainer(PG_IMAGE) as postgres:
        url = (
            f"postgresql+psycopg://{postgres.username}:{postgres.password}"
            f"@{postgres.get_container_host_ip()}:{postgres.get_exposed_port(5432)}/{postgres.dbname}"
        )
        os.environ["DATABASE__URL"] = url
        get_settings.cache_clear()
        alembic_cfg = Config("alembic.ini")
        command.upgrade(alembic_cfg, "head")
        yield url
        os.environ.pop("DATABASE__URL", None)
        get_settings.cache_clear()


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings()


@pytest.fixture(scope="session")
async def engine(pg_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(pg_url)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
async def db(
    session_factory: async_sessionmaker[AsyncSession], engine: AsyncEngine
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
    # 用例之间互不影响
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))


def _client_factory(pg_url: str):  # type: ignore[no-untyped-def]
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def factory(settings: Settings | None = None) -> AsyncIterator[AsyncClient]:
        # 无论传入什么配置，数据库一律指向测试容器
        database = DatabaseSettings(url=pg_url)
        settings = (
            settings.model_copy(update={"database": database})
            if settings
            else Settings(database=database)
        )
        app = create_app(settings)
        # 冷启动时 psycopg 建池 + checkpointer 建表可能超过默认 5s
        async with LifespanManager(app, startup_timeout=30, shutdown_timeout=30):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as api_client:
                yield api_client

    return factory


@pytest.fixture
def make_client(pg_url: str):  # type: ignore[no-untyped-def]
    return _client_factory(pg_url)


@pytest.fixture
async def client(pg_url: str) -> AsyncIterator[AsyncClient]:
    settings = Settings(database=DatabaseSettings(url=pg_url))
    async with _client_factory(pg_url)(settings) as api_client:
        yield api_client


@pytest.fixture
async def demo(db: AsyncSession) -> dict[str, uuid.UUID]:
    ids = await seed_demo(db, Settings())
    # API 走独立的引擎与会话，种子数据必须提交后才可见
    await db.commit()
    return ids


async def login(client: AsyncClient, username: str, password: str = DEMO_PASSWORD) -> str:
    resp = await client.post(
        "/api/v1/auth/login", data={"username": username, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return str(resp.json()["access_token"])


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
