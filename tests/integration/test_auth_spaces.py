"""认证与空间接口的集成测试：登录、/auth/me、403、成员管理。"""

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog
from tests.integration.conftest import auth_header, login

pytestmark = pytest.mark.integration


async def test_login_success_and_me(client: AsyncClient, demo: dict, db: AsyncSession) -> None:
    token = await login(client, "alice")
    resp = await client.get("/api/v1/auth/me", headers=auth_header(token))
    assert resp.status_code == 200
    data = resp.json()
    assert data["username"] == "alice"
    assert data["department"]["code"] == "finance"
    assert data["max_clearance"] == "confidential"
    assert data["is_superuser"] is False
    roles = {item["space_id"]: item["role"] for item in data["space_roles"]}
    assert "owner" in roles.values()

    # 登录写入审计日志
    count = await db.scalar(select(func.count()).select_from(AuditLog))
    assert count is not None and count >= 1


async def test_login_failure_is_uniform(client: AsyncClient, demo: dict) -> None:
    wrong_password = await client.post(
        "/api/v1/auth/login", data={"username": "alice", "password": "wrong"}
    )
    unknown_user = await client.post(
        "/api/v1/auth/login", data={"username": "ghost", "password": "x"}
    )
    assert wrong_password.status_code == 401
    assert unknown_user.status_code == 401
    # 不区分"用户不存在"和"密码错误"
    assert wrong_password.json()["error"]["message"] == unknown_user.json()["error"]["message"]


async def test_space_access_rules(client: AsyncClient, demo: dict) -> None:
    bob_token = await login(client, "bob")
    finance_space = str(demo["space:finance-internal"])
    public_space = str(demo["space:company-policy"])
    rd_space = str(demo["space:rd-docs"])

    # 非成员访问非公开空间 → 403
    resp = await client.get(f"/api/v1/spaces/{finance_space}", headers=auth_header(bob_token))
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"

    # 公开空间：任何登录用户可读
    resp = await client.get(f"/api/v1/spaces/{public_space}", headers=auth_header(bob_token))
    assert resp.status_code == 200

    # bob 是 rd-docs 的 editor，可读
    resp = await client.get(f"/api/v1/spaces/{rd_space}", headers=auth_header(bob_token))
    assert resp.status_code == 200

    # 列表只返回有访问权的空间（含公开空间）
    resp = await client.get("/api/v1/spaces", headers=auth_header(bob_token))
    assert resp.status_code == 200
    slugs = {item["slug"] for item in resp.json()}
    assert slugs == {"company-policy", "rd-docs"}


async def test_member_management_role_guards(client: AsyncClient, demo: dict) -> None:
    rd_space = str(demo["space:rd-docs"])
    bob_token = await login(client, "bob")
    admin_token = await login(client, "admin")

    # bob 是 editor，不能加成员
    resp = await client.post(
        f"/api/v1/spaces/{rd_space}/members",
        headers=auth_header(bob_token),
        json={"user_id": str(demo["user:carol"]), "role": "viewer"},
    )
    assert resp.status_code == 403

    # owner 可以加成员
    resp = await client.post(
        f"/api/v1/spaces/{rd_space}/members",
        headers=auth_header(admin_token),
        json={"user_id": str(demo["user:dave"]), "role": "viewer"},
    )
    assert resp.status_code == 201
    assert resp.json()["username"] == "dave"

    # 重复添加 → 409
    resp = await client.post(
        f"/api/v1/spaces/{rd_space}/members",
        headers=auth_header(admin_token),
        json={"user_id": str(demo["user:dave"]), "role": "viewer"},
    )
    assert resp.status_code == 409

    # 不能移除最后一名 owner
    resp = await client.delete(
        f"/api/v1/spaces/{rd_space}/members/{demo['user:admin']}",
        headers=auth_header(admin_token),
    )
    assert resp.status_code == 400

    # 移除普通成员成功
    resp = await client.delete(
        f"/api/v1/spaces/{rd_space}/members/{demo['user:dave']}",
        headers=auth_header(admin_token),
    )
    assert resp.status_code == 204


async def test_no_token_is_unauthorized(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/auth/me")
    assert resp.status_code == 401
