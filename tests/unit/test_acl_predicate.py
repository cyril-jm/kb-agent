"""build_acl_predicate 的单元测试：覆盖六种权限场景，不需要数据库。"""

import uuid

import pytest
from sqlalchemy import ColumnElement

from app.db.models.enums import Clearance, SpaceRole
from app.rag.acl_predicate import build_acl_predicate
from app.services.acl import AccessScope, Principal

pytestmark = pytest.mark.security


def make_scope(
    space_roles: dict[uuid.UUID, SpaceRole],
    *,
    is_superuser: bool = False,
    dept_scope: list[uuid.UUID] | None = None,
    user_id: uuid.UUID | None = None,
    max_clearance: Clearance = Clearance.INTERNAL,
) -> AccessScope:
    principal = Principal(
        user_id=user_id or uuid.uuid4(),
        is_superuser=is_superuser,
        dept_scope_ids=frozenset(dept_scope or []),
        max_clearance=max_clearance,
    )
    return AccessScope(principal=principal, space_roles=dict(space_roles))


def compile_sql(predicate: ColumnElement[bool]) -> str:
    return str(predicate.compile(compile_kwargs={"literal_binds": False}))


def flatten_params(predicate: ColumnElement[bool]) -> list[object]:
    flat: list[object] = []
    for value in predicate.compile().params.values():
        if isinstance(value, list):
            flat.extend(value)
        else:
            flat.append(value)
    return flat


def test_superuser_gets_unconditional_true() -> None:
    scope = make_scope({}, is_superuser=True)
    assert str(build_acl_predicate(scope)) == "true"


def test_no_access_gets_unconditional_false() -> None:
    scope = make_scope({})
    assert str(build_acl_predicate(scope)) == "false"


def test_owner_space_bypasses_visibility_and_clearance() -> None:
    space_id = uuid.uuid4()
    scope = make_scope({space_id: SpaceRole.OWNER})
    predicate = build_acl_predicate(scope, space_ids=[space_id])
    sql = compile_sql(predicate)
    assert "space_id IN" in sql
    # owner 不受可见性与密级限制（审核需要看到全部待审内容）
    assert "visibility" not in sql
    assert "clearance" not in sql
    assert space_id in flatten_params(predicate)


def test_other_space_applies_visibility_rules() -> None:
    space_id = uuid.uuid4()
    dept_ids = [uuid.uuid4(), uuid.uuid4()]
    user_id = uuid.uuid4()
    scope = make_scope({space_id: SpaceRole.VIEWER}, dept_scope=dept_ids, user_id=user_id)
    predicate = build_acl_predicate(scope, space_ids=[space_id])
    sql = compile_sql(predicate)
    # 公开、部门重叠、本人可见三个分支都要出现
    assert "visibility" in sql
    assert "department_ids &&" in sql
    assert "owner_id =" in sql
    # 密级上限：internal 用户读不到 confidential
    assert "clearance <=" in sql
    params = flatten_params(predicate)
    assert set(dept_ids).issubset(set(params))
    assert user_id in params


def test_clearance_uses_max_clearance_value() -> None:
    space_id = uuid.uuid4()
    scope = make_scope({space_id: SpaceRole.VIEWER}, max_clearance=Clearance.PUBLIC)
    predicate = build_acl_predicate(scope, space_ids=[space_id])
    compile_sql(predicate)
    # 只允许 public
    assert Clearance.PUBLIC.value in flatten_params(predicate)


def test_owner_and_other_spaces_combine_with_or() -> None:
    owner_space = uuid.uuid4()
    other_space = uuid.uuid4()
    scope = make_scope({owner_space: SpaceRole.OWNER, other_space: SpaceRole.VIEWER})
    predicate = build_acl_predicate(scope, space_ids=[owner_space, other_space])
    sql = compile_sql(predicate)
    assert "OR" in sql.upper()
    assert "clearance <=" in sql  # other 分支带密级限制
    assert "visibility" in sql
