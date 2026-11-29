"""权限主体与可见范围。每个请求开始时由服务端计算，不信任任何外部输入。"""

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Department, Space, SpaceMember, User
from app.db.models.enums import Clearance, SpaceRole


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    is_superuser: bool
    # 所在部门的全部祖先部门及自身
    dept_scope_ids: frozenset[uuid.UUID]
    max_clearance: Clearance


@dataclass(frozen=True)
class AccessScope:
    principal: Principal
    # 有访问权的空间及角色；公开空间对所有登录用户记为 viewer
    space_roles: Mapping[uuid.UUID, SpaceRole]

    def role_of(self, space_id: uuid.UUID) -> SpaceRole | None:
        return self.space_roles.get(space_id)

    def owner_space_ids(self, within: Iterable[uuid.UUID] | None = None) -> list[uuid.UUID]:
        base = [sid for sid, role in self.space_roles.items() if role == SpaceRole.OWNER]
        if within is None:
            return base
        wanted = set(within)
        return [sid for sid in base if sid in wanted]

    def other_space_ids(self, within: Iterable[uuid.UUID] | None = None) -> list[uuid.UUID]:
        base = [sid for sid, role in self.space_roles.items() if role != SpaceRole.OWNER]
        if within is None:
            return base
        wanted = set(within)
        return [sid for sid in base if sid in wanted]


@dataclass(frozen=True)
class SpaceAccess:
    """路由依赖 require_role 的校验结果。"""

    space_id: uuid.UUID
    role: SpaceRole


async def load_access_scope(session: AsyncSession, user: User) -> AccessScope:
    dept_scope: set[uuid.UUID] = set()
    if user.department_id is not None:
        department = await session.get(Department, user.department_id)
        if department is not None:
            dept_scope = {uuid.UUID(part) for part in department.path.split("/") if part}

    member_rows = await session.execute(
        select(SpaceMember.space_id, SpaceMember.role).where(SpaceMember.user_id == user.id)
    )
    space_roles: dict[uuid.UUID, SpaceRole] = dict(member_rows.all())

    public_ids = await session.execute(select(Space.id).where(Space.is_public.is_(True)))
    for space_id in public_ids.scalars():
        space_roles.setdefault(space_id, SpaceRole.VIEWER)

    principal = Principal(
        user_id=user.id,
        is_superuser=user.is_superuser,
        dept_scope_ids=frozenset(dept_scope),
        max_clearance=user.max_clearance,
    )
    return AccessScope(principal=principal, space_roles=space_roles)
