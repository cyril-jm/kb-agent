"""管理员账号管理的集成测试：权限门槛与增删改查、审计留痕、部门移动。"""

import json
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DatabaseSettings, Settings
from app.db.models import User
from app.services.acl import load_access_scope
from tests.integration.conftest import auth_header, login

pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture
async def admin_client(make_client, pg_url: str):  # type: ignore[no-untyped-def]
    async with make_client(Settings(database=DatabaseSettings(url=pg_url))) as api_client:
        yield api_client


async def _create_user(client: AsyncClient, token: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "username": "newcomer",
        "password": "Str0ngPass!x",
        "display_name": "新同事",
        "is_superuser": False,
    }
    payload.update(overrides)
    resp = await client.post("/api/v1/admin/users", json=payload, headers=auth_header(token))
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


async def _create_dept(
    client: AsyncClient,
    token: str,
    code: str,
    name: str,
    parent_id: str | None = None,
) -> dict[str, object]:
    resp = await client.post(
        "/api/v1/admin/departments",
        json={"code": code, "name": name, "parent_id": parent_id},
        headers=auth_header(token),
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


async def test_non_admin_cannot_access(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "bob")
    resp = await admin_client.get("/api/v1/admin/users", headers=auth_header(token))
    assert resp.status_code == 403


async def test_list_and_create(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    listed = await admin_client.get("/api/v1/admin/users", headers=auth_header(token))
    assert listed.status_code == 200
    usernames = {u["username"] for u in listed.json()}
    assert {"admin", "alice", "bob"} <= usernames

    created = await _create_user(admin_client, token)
    assert created["is_superuser"] is False
    assert created["is_active"] is True

    # 新账号可以登录
    login_resp = await admin_client.post(
        "/api/v1/auth/login", data={"username": "newcomer", "password": "Str0ngPass!x"}
    )
    assert login_resp.status_code == 200


async def test_create_duplicate_conflict(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    resp = await admin_client.post(
        "/api/v1/admin/users",
        json={
            "username": "bob",
            "password": "Str0ngPass!x",
            "display_name": "重复名",
        },
        headers=auth_header(token),
    )
    assert resp.status_code == 409


async def test_update_and_reset_password(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    created = await _create_user(admin_client, token)
    user_id = str(created["id"])

    patched = await admin_client.patch(
        f"/api/v1/admin/users/{user_id}",
        json={"display_name": "改名了", "password": "NewPass!2345"},
        headers=auth_header(token),
    )
    assert patched.status_code == 200
    assert patched.json()["display_name"] == "改名了"

    # 旧密码失效，新密码可用
    old_login = await admin_client.post(
        "/api/v1/auth/login", data={"username": "newcomer", "password": "Str0ngPass!x"}
    )
    assert old_login.status_code == 401
    new_login = await admin_client.post(
        "/api/v1/auth/login", data={"username": "newcomer", "password": "NewPass!2345"}
    )
    assert new_login.status_code == 200


async def test_deactivated_user_cannot_login(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    created = await _create_user(admin_client, token)
    user_id = str(created["id"])

    patched = await admin_client.patch(
        f"/api/v1/admin/users/{user_id}",
        json={"is_active": False},
        headers=auth_header(token),
    )
    assert patched.status_code == 200
    login_resp = await admin_client.post(
        "/api/v1/auth/login", data={"username": "newcomer", "password": "Str0ngPass!x"}
    )
    assert login_resp.status_code == 401


async def test_cannot_demote_or_delete_self(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    me = (await admin_client.get("/api/v1/auth/me", headers=auth_header(token))).json()

    demote = await admin_client.patch(
        f"/api/v1/admin/users/{me['id']}",
        json={"is_superuser": False},
        headers=auth_header(token),
    )
    assert demote.status_code == 409

    delete_self = await admin_client.delete(
        f"/api/v1/admin/users/{me['id']}", headers=auth_header(token)
    )
    assert delete_self.status_code == 409


async def test_delete_user_with_records_conflicts(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    me = (await admin_client.get("/api/v1/auth/me", headers=auth_header(token))).json()
    alice = await login(admin_client, "alice")
    _ = alice  # alice 有空间成员记录，删除应被外键拦截转成 409
    users = (await admin_client.get("/api/v1/admin/users", headers=auth_header(token))).json()
    alice_id = next(u["id"] for u in users if u["username"] == "alice")
    _ = me

    resp = await admin_client.delete(f"/api/v1/admin/users/{alice_id}", headers=auth_header(token))
    assert resp.status_code == 409


async def test_departments_list(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    resp = await admin_client.get("/api/v1/admin/departments", headers=auth_header(token))
    assert resp.status_code == 200
    names = {d["name"] for d in resp.json()}
    assert "研发中心" in names


# ---- 部门管理 ----


async def test_department_crud(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")

    created = await admin_client.post(
        "/api/v1/admin/departments",
        json={"code": "ops-dept", "name": "运营保障组"},
        headers=auth_header(token),
    )
    assert created.status_code == 201, created.text
    dept_id = created.json()["id"]

    # 重名 code 冲突
    dup = await admin_client.post(
        "/api/v1/admin/departments",
        json={"code": "ops-dept", "name": "重复编码"},
        headers=auth_header(token),
    )
    assert dup.status_code == 409

    # 改名
    patched = await admin_client.patch(
        f"/api/v1/admin/departments/{dept_id}",
        json={"name": "QA 组"},
        headers=auth_header(token),
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "QA 组"

    # 有账号归属时不能删（把 bob 挪进来再删）
    me_users = (await admin_client.get("/api/v1/admin/users", headers=auth_header(token))).json()
    bob_id = next(u["id"] for u in me_users if u["username"] == "bob")
    await admin_client.patch(
        f"/api/v1/admin/users/{bob_id}",
        json={"department_id": dept_id},
        headers=auth_header(token),
    )
    conflict = await admin_client.delete(
        f"/api/v1/admin/departments/{dept_id}", headers=auth_header(token)
    )
    assert conflict.status_code == 409

    # 移走账号后可删
    await admin_client.patch(
        f"/api/v1/admin/users/{bob_id}",
        json={"department_id": None},
        headers=auth_header(token),
    )
    removed = await admin_client.delete(
        f"/api/v1/admin/departments/{dept_id}", headers=auth_header(token)
    )
    assert removed.status_code == 204

    # 部门操作应留痕
    logs = (await admin_client.get("/api/v1/admin/audit-logs", headers=auth_header(token))).json()
    actions = [log["action"] for log in logs]
    assert "department.create" in actions
    assert "department.update" in actions
    assert "department.delete" in actions


async def test_department_nested_path(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    parent = await admin_client.post(
        "/api/v1/admin/departments",
        json={"code": "rd-parent", "name": "研发大组"},
        headers=auth_header(token),
    )
    child = await admin_client.post(
        "/api/v1/admin/departments",
        json={"code": "rd-child", "name": "研发子组", "parent_id": parent.json()["id"]},
        headers=auth_header(token),
    )
    assert child.status_code == 201, child.text

    # 有下级部门时不能删父部门
    conflict = await admin_client.delete(
        f"/api/v1/admin/departments/{parent.json()['id']}", headers=auth_header(token)
    )
    assert conflict.status_code == 409


async def test_department_move(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    hdr = auth_header(token)

    a = await _create_dept(admin_client, token, "mv-a", "A 部")
    a2 = await _create_dept(admin_client, token, "mv-a2", "A 子组", str(a["id"]))
    a3 = await _create_dept(admin_client, token, "mv-a3", "A 孙组", str(a2["id"]))
    b = await _create_dept(admin_client, token, "mv-b", "B 部")

    # 将 A 移到 B 下：三层 path 级联，code 与子树父子关系不变
    moved = await admin_client.patch(
        f"/api/v1/admin/departments/{a['id']}",
        json={"parent_id": b["id"]},
        headers=hdr,
    )
    assert moved.status_code == 200, moved.text
    depts = {
        d["code"]: d
        for d in (await admin_client.get("/api/v1/admin/departments", headers=hdr)).json()
    }
    assert depts["mv-a"]["path"] == f"/{b['id']}/{a['id']}/"
    assert depts["mv-a2"]["path"] == f"/{b['id']}/{a['id']}/{a2['id']}/"
    assert depts["mv-a3"]["path"] == f"/{b['id']}/{a['id']}/{a2['id']}/{a3['id']}/"
    assert depts["mv-a"]["parent_id"] == b["id"]
    assert depts["mv-a2"]["parent_id"] == a["id"]

    # 环路防护：把 B 移到自己的孙子 A3 下 → 409
    cycle = await admin_client.patch(
        f"/api/v1/admin/departments/{b['id']}",
        json={"parent_id": a3["id"]},
        headers=hdr,
    )
    assert cycle.status_code == 409

    # 移到自身的子部门 → 409
    to_self = await admin_client.patch(
        f"/api/v1/admin/departments/{a['id']}",
        json={"parent_id": a2["id"]},
        headers=hdr,
    )
    assert to_self.status_code == 409

    # 目标父部门不存在 → 404
    missing = await admin_client.patch(
        f"/api/v1/admin/departments/{a['id']}",
        json={"parent_id": str(uuid.uuid4())},
        headers=hdr,
    )
    assert missing.status_code == 404

    # name 与 parent_id 都未提供有效变更 → 400
    empty = await admin_client.patch(f"/api/v1/admin/departments/{a['id']}", json={}, headers=hdr)
    assert empty.status_code == 400

    # 移回根：parent_id 置空
    to_root = await admin_client.patch(
        f"/api/v1/admin/departments/{a['id']}",
        json={"parent_id": None},
        headers=hdr,
    )
    assert to_root.status_code == 200
    depts = {
        d["code"]: d
        for d in (await admin_client.get("/api/v1/admin/departments", headers=hdr)).json()
    }
    assert depts["mv-a"]["path"] == f"/{a['id']}/"
    assert depts["mv-a2"]["path"] == f"/{a['id']}/{a2['id']}/"
    assert depts["mv-a3"]["path"] == f"/{a['id']}/{a2['id']}/{a3['id']}/"

    # 两次移动都写 department.move 审计，含前后父部门与迁移子树规模
    logs = (await admin_client.get("/api/v1/admin/audit-logs", headers=hdr)).json()
    move_logs = [
        log
        for log in logs
        if log["action"] == "department.move" and log["resource_id"] == str(a["id"])
    ]
    assert len(move_logs) == 2
    assert all(log["detail"]["moved"] == 3 for log in move_logs)
    assert {log["detail"]["parent_id"]["after"] for log in move_logs} == {b["id"], None}


async def test_department_move_updates_acl_scope(
    admin_client: AsyncClient, demo: dict, db: AsyncSession
) -> None:
    token = await login(admin_client, "admin")
    a = await _create_dept(admin_client, token, "acl-a", "ACL A 部")
    a_child = await _create_dept(admin_client, token, "acl-a2", "ACL 子组", str(a["id"]))
    b = await _create_dept(admin_client, token, "acl-b", "ACL B 部")

    created = await _create_user(
        admin_client,
        token,
        username="deptuser",
        display_name="部门用户",
        department_id=a_child["id"],
    )
    user_id = uuid.UUID(str(created["id"]))

    # 初始 dept_scope：自身与祖先 A
    user = await db.get(User, user_id)
    scope = await load_access_scope(db, user)
    assert scope.principal.dept_scope_ids == {
        uuid.UUID(str(a["id"])),
        uuid.UUID(str(a_child["id"])),
    }

    # 将 A 移到 B 下后，下一次解析自动带上新祖先（path 实时生效，无缓存失效）
    moved = await admin_client.patch(
        f"/api/v1/admin/departments/{a['id']}",
        json={"parent_id": b["id"]},
        headers=auth_header(token),
    )
    assert moved.status_code == 200

    db.expire_all()  # 本会话缓存了移动前的部门行，失效后重读
    user = await db.get(User, user_id)
    scope = await load_access_scope(db, user)
    assert scope.principal.dept_scope_ids == {
        uuid.UUID(str(b["id"])),
        uuid.UUID(str(a["id"])),
        uuid.UUID(str(a_child["id"])),
    }


# ---- 审计日志 ----


async def test_audit_logs_readable(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    # 登录本身也会写审计
    logs = (await admin_client.get("/api/v1/admin/audit-logs", headers=auth_header(token))).json()
    assert logs, "审计日志不应为空"
    latest = logs[0]
    assert {"id", "created_at", "actor_username", "action", "resource_type"} <= set(latest)
    assert latest["actor_username"] == "admin"
    # 非管理员不可读
    bob_token = await login(admin_client, "bob")
    denied = await admin_client.get("/api/v1/admin/audit-logs", headers=auth_header(bob_token))
    assert denied.status_code == 403


async def test_user_audit_trail(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    created = await _create_user(admin_client, token)
    user_id = str(created["id"])

    # 提升为管理员：审计记 is_superuser 前后值
    promote = await admin_client.patch(
        f"/api/v1/admin/users/{user_id}",
        json={"is_superuser": True},
        headers=auth_header(token),
    )
    assert promote.status_code == 200

    # 重置密码：只记重置标记，不落口令
    reset = await admin_client.patch(
        f"/api/v1/admin/users/{user_id}",
        json={"password": "Another!2345"},
        headers=auth_header(token),
    )
    assert reset.status_code == 200

    # 失败路径（自停用 409）不应产生成功审计
    me = (await admin_client.get("/api/v1/auth/me", headers=auth_header(token))).json()
    failed = await admin_client.patch(
        f"/api/v1/admin/users/{me['id']}",
        json={"is_active": False},
        headers=auth_header(token),
    )
    assert failed.status_code == 409

    # 创建第二个账号再删除
    await _create_user(admin_client, token, username="todelete", display_name="待删")
    users = (await admin_client.get("/api/v1/admin/users", headers=auth_header(token))).json()
    todelete_id = next(u["id"] for u in users if u["username"] == "todelete")
    removed = await admin_client.delete(
        f"/api/v1/admin/users/{todelete_id}", headers=auth_header(token)
    )
    assert removed.status_code == 204

    logs = (await admin_client.get("/api/v1/admin/audit-logs", headers=auth_header(token))).json()
    actions = {log["action"] for log in logs}
    assert {"user.create", "user.update", "user.delete"} <= actions

    create_log = next(
        log for log in logs if log["action"] == "user.create" and log["resource_id"] == user_id
    )
    assert create_log["detail"]["username"] == "newcomer"
    assert create_log["detail"]["is_superuser"] is False
    assert create_log["detail"]["max_clearance"] == "internal"

    promote_log = next(
        log
        for log in logs
        if log["action"] == "user.update"
        and log["resource_id"] == user_id
        and "is_superuser" in log["detail"]
    )
    assert promote_log["detail"]["is_superuser"] == {"before": False, "after": True}

    reset_log = next(
        log
        for log in logs
        if log["action"] == "user.update" and log["detail"].get("password_reset")
    )
    assert reset_log["resource_id"] == user_id

    delete_log = next(log for log in logs if log["action"] == "user.delete")
    assert delete_log["detail"]["username"] == "todelete"

    # 任何口令内容不得进入审计明细
    for log in logs:
        blob = json.dumps(log["detail"], ensure_ascii=False)
        assert "Str0ngPass!x" not in blob
        assert "Another!2345" not in blob

    # 自停用失败没有留下 user.update 审计
    assert not [
        log for log in logs if log["action"] == "user.update" and log["resource_id"] == me["id"]
    ]


# ---- 空间成员查找 ----


async def test_space_user_lookup(admin_client: AsyncClient, demo: dict) -> None:
    token = await login(admin_client, "admin")
    space_id = str(demo["space:company-policy"])

    found = await admin_client.get(
        f"/api/v1/spaces/{space_id}/user-lookup",
        params={"username": "bob"},
        headers=auth_header(token),
    )
    assert found.status_code == 200
    assert found.json()["username"] == "bob"

    missing = await admin_client.get(
        f"/api/v1/spaces/{space_id}/user-lookup",
        params={"username": "nobody-here"},
        headers=auth_header(token),
    )
    assert missing.status_code == 404

    # 普通成员不能用该接口（Owner 专属）
    bob_token = await login(admin_client, "bob")
    denied = await admin_client.get(
        f"/api/v1/spaces/{space_id}/user-lookup",
        params={"username": "alice"},
        headers=auth_header(bob_token),
    )
    assert denied.status_code == 403
