"""健康检查与中间件的单元测试（不需要数据库）。"""

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app


def make_client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_healthz_returns_ok() -> None:
    app = create_app(Settings())
    async with make_client(app) as client:
        resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_response_has_request_id_header() -> None:
    app = create_app(Settings())
    async with make_client(app) as client:
        resp = await client.get("/healthz")
    assert resp.headers.get("x-request-id")


async def test_request_id_passthrough() -> None:
    app = create_app(Settings())
    async with make_client(app) as client:
        resp = await client.get("/healthz", headers={"X-Request-Id": "fixed-id"})
    assert resp.headers.get("x-request-id") == "fixed-id"


_WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


async def test_serves_spa_at_root() -> None:
    """构建产物存在时：根路径返回前端页面，SPA 路由回退 index.html，API 不受影响。"""
    if not (_WEB_DIST / "index.html").exists():
        pytest.skip("web/dist 未构建（npm run build），跳过 SPA 托管测试")
    app = create_app(Settings())
    async with make_client(app) as client:
        page = await client.get("/")
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        # 站点更名（b411055）后以新标题为断言
        assert "KB Agent 企业智能助手" in page.text
        # SPA history 路由回退 index.html
        deep = await client.get("/documents")
        assert deep.status_code == 200
        assert "text/html" in deep.headers["content-type"]
        # API 路由优先于静态挂载
        healthz = await client.get("/healthz")
        assert healthz.status_code == 200
        # API 不存在的路径保持真实 404，不回退页面
        missing = await client.get("/api/v1/no-such-endpoint")
        assert missing.status_code == 404
