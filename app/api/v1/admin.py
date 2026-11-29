"""管理员后台：账号增删改查、部门管理、审计日志查看。仅 is_superuser 可访问。

账号角色固定两种：管理员（is_superuser=True）与普通成员；创建时分配。
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.security import hash_password
from app.db.models import AuditLog, Department, User
from app.schemas.admin import (
    AdminUserCreate,
    AdminUserOut,
    AdminUserUpdate,
    AuditLogOut,
    DepartmentCreate,
    DepartmentOut,
    DepartmentUpdate,
)
from app.services.audit import write_audit

router = APIRouter(prefix="/admin", tags=["admin"])


async def get_admin_user(current_user: CurrentUser) -> User:
    if not current_user.is_superuser:
        raise ForbiddenError("需要管理员权限")
    return current_user


async def _load_user(session, user_id: uuid.UUID) -> User:  # type: ignore[no-untyped-def]
    user: User | None = await session.get(User, user_id)
    if user is None:
        raise NotFoundError("账号不存在")
    return user


async def _department_names(  # type: ignore[no-untyped-def]
    session, ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(
        select(Department.id, Department.name).where(Department.id.in_(ids))
    )
    return {dept_id: name for dept_id, name in rows.all()}


async def _to_out(session, user: User) -> AdminUserOut:  # type: ignore[no-untyped-def]
    names = await _department_names(session, {user.department_id} if user.department_id else set())
    return AdminUserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        department_id=user.department_id,
        department_name=names.get(user.department_id) if user.department_id else None,
        is_superuser=user.is_superuser,
        is_active=user.is_active,
        max_clearance=user.max_clearance,
        created_at=user.created_at,
    )


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _user_change_detail(  # type: ignore[no-untyped-def]
    session, user: User, data: dict[str, Any]
) -> dict[str, Any]:
    """账号更新的审计明细：逐字段记 before/after；口令只记重置标记，不落内容。"""
    detail: dict[str, Any] = {}
    dept_names: dict[uuid.UUID, str] = {}
    if "department_id" in data:
        ids = {v for v in (user.department_id, data["department_id"]) if v is not None}
        dept_names = await _department_names(session, ids)
    for field, after in data.items():
        if field == "password":
            detail["password_reset"] = True
            continue
        before = getattr(user, field, None)
        if before == after:
            continue
        if field == "department_id":
            detail[field] = {
                "before": str(before) if before else None,
                "after": str(after) if after else None,
                "before_name": dept_names.get(before) if before else None,
                "after_name": dept_names.get(after) if after else None,
            }
        elif field == "max_clearance":
            detail[field] = {
                "before": before.value if before is not None else None,
                "after": after.value if after is not None else None,
            }
        else:
            detail[field] = {"before": before, "after": after}
    return detail


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(
    session: DbSession,
    _admin: User = Depends(get_admin_user),
) -> list[AdminUserOut]:
    users = (await session.execute(select(User).order_by(User.created_at))).scalars().all()
    names = await _department_names(session, {u.department_id for u in users if u.department_id})
    return [
        AdminUserOut(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            email=u.email,
            department_id=u.department_id,
            department_name=names.get(u.department_id) if u.department_id else None,
            is_superuser=u.is_superuser,
            is_active=u.is_active,
            max_clearance=u.max_clearance,
            created_at=u.created_at,
        )
        for u in users
    ]


@router.post("/users", response_model=AdminUserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: AdminUserCreate,
    request: Request,
    session: DbSession,
    _admin: User = Depends(get_admin_user),
) -> AdminUserOut:
    user = User(
        username=payload.username,
        email=payload.email,
        hashed_password=hash_password(payload.password),
        display_name=payload.display_name,
        department_id=payload.department_id,
        max_clearance=payload.max_clearance,
        is_superuser=payload.is_superuser,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("用户名或邮箱已存在") from exc
    await write_audit(
        session,
        actor_id=_admin.id,
        action="user.create",
        resource_type="user",
        resource_id=user.id,
        detail={
            "username": user.username,
            "is_superuser": user.is_superuser,
            "max_clearance": user.max_clearance.value,
            "department_id": str(user.department_id) if user.department_id else None,
        },
        ip=_client_ip(request),
    )
    await session.commit()
    return await _to_out(session, user)


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdate,
    request: Request,
    session: DbSession,
    admin: User = Depends(get_admin_user),
) -> AdminUserOut:
    user = await _load_user(session, user_id)
    data = payload.model_dump(exclude_unset=True)
    # 明细须在变更落库前按旧值计算
    detail = await _user_change_detail(session, user, data)
    if "password" in data:
        user.hashed_password = hash_password(data.pop("password"))
    if data.get("is_superuser") is False and user.id == admin.id:
        raise ConflictError("不能撤销自己的管理员角色")
    if data.get("is_active") is False and user.id == admin.id:
        raise ConflictError("不能停用自己的账号")
    for field, value in data.items():
        setattr(user, field, value)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("邮箱已被其他账号使用") from exc
    await write_audit(
        session,
        actor_id=admin.id,
        action="user.update",
        resource_type="user",
        resource_id=user.id,
        detail=detail,
        ip=_client_ip(request),
    )
    await session.commit()
    return await _to_out(session, user)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: uuid.UUID,
    request: Request,
    session: DbSession,
    admin: User = Depends(get_admin_user),
) -> None:
    if user_id == admin.id:
        raise ConflictError("不能删除自己的账号")
    user = await _load_user(session, user_id)
    username = user.username
    try:
        await session.delete(user)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("该账号存在会话或文档记录，请先停用账号") from exc
    await write_audit(
        session,
        actor_id=admin.id,
        action="user.delete",
        resource_type="user",
        resource_id=user_id,
        detail={"username": username},
        ip=_client_ip(request),
    )
    await session.commit()


@router.get("/departments", response_model=list[DepartmentOut])
async def list_departments(
    session: DbSession,
    _admin: User = Depends(get_admin_user),
) -> list[DepartmentOut]:
    rows = await session.execute(select(Department).order_by(Department.created_at))
    return [DepartmentOut.model_validate(d) for d in rows.scalars().all()]


@router.post("/departments", response_model=DepartmentOut, status_code=status.HTTP_201_CREATED)
async def create_department(
    payload: DepartmentCreate,
    request: Request,
    session: DbSession,
    admin: User = Depends(get_admin_user),
) -> DepartmentOut:
    parent: Department | None = None
    if payload.parent_id is not None:
        parent = await session.get(Department, payload.parent_id)
        if parent is None:
            raise NotFoundError("上级部门不存在")
    department = Department(
        code=payload.code,
        name=payload.name,
        parent_id=payload.parent_id,
        # path 非空列：先写占位，flush 拿到 id 后写真实物化路径
        path=(parent.path if parent else "") + "/",
    )
    session.add(department)
    try:
        await session.flush()
        # 物化路径 = 祖先与自身 id 依次用 / 连接，与 seed 的口径一致
        parent_path = parent.path if parent else "/"
        department.path = f"{parent_path}{department.id}/"
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("部门编码已存在") from exc
    await write_audit(
        session,
        actor_id=admin.id,
        action="department.create",
        resource_type="department",
        resource_id=department.id,
        detail={"code": department.code, "name": department.name},
        ip=_client_ip(request),
    )
    await session.commit()
    return DepartmentOut.model_validate(department)


@router.patch("/departments/{department_id}", response_model=DepartmentOut)
async def update_department(
    department_id: uuid.UUID,
    payload: DepartmentUpdate,
    request: Request,
    session: DbSession,
    admin: User = Depends(get_admin_user),
) -> DepartmentOut:
    department = await session.get(Department, department_id)
    if department is None:
        raise NotFoundError("部门不存在")

    fields = payload.model_fields_set
    new_name: str | None = payload.name if "name" in fields and payload.name is not None else None
    move = "parent_id" in fields and payload.parent_id != department.parent_id
    rename = new_name is not None and new_name != department.name
    if not rename and not move:
        raise BadRequestError("name 与 parent_id 至少提供一个有效变更")

    new_parent: Department | None = None
    if move and payload.parent_id is not None:
        new_parent = await session.get(Department, payload.parent_id)
        if new_parent is None:
            raise NotFoundError("上级部门不存在")
        # 环路防护：目标父在自身子树内（物化路径以自身 path 为前缀）
        if new_parent.path.startswith(department.path):
            raise ConflictError("不能将部门移动到自身或其子部门之下")

    old_name = department.name
    if rename and new_name is not None:
        department.name = new_name

    if move:
        # 单条前缀替换覆盖自身与全部后代：path 前缀即子树判别式，
        # 自身后缀为空串，恰好与新前缀拼接得到自身新路径
        old_prefix = department.path
        new_prefix = (new_parent.path if new_parent else "/") + f"{department.id}/"
        result = await session.execute(
            update(Department)
            .where(Department.path.like(f"{old_prefix}%"))
            .values(path=func.concat(new_prefix, func.substr(Department.path, len(old_prefix) + 1)))
            .returning(Department.id)
            .execution_options(synchronize_session=False)
        )
        moved_ids = result.scalars().all()
        before_parent_id = department.parent_id
        department.parent_id = payload.parent_id
        department.path = new_prefix
        detail: dict[str, Any] = {
            "code": department.code,
            "parent_id": {
                "before": str(before_parent_id) if before_parent_id else None,
                "after": str(payload.parent_id) if payload.parent_id else None,
            },
            "moved": len(moved_ids),
        }
        if rename:
            detail["name"] = {"before": old_name, "after": department.name}
        action = "department.move"
    else:
        detail = {"before": old_name, "after": department.name}
        action = "department.update"

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("部门更新失败") from exc
    await write_audit(
        session,
        actor_id=admin.id,
        action=action,
        resource_type="department",
        resource_id=department.id,
        detail=detail,
        ip=_client_ip(request),
    )
    await session.commit()
    return DepartmentOut.model_validate(department)


@router.delete("/departments/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_department(
    department_id: uuid.UUID,
    request: Request,
    session: DbSession,
    admin: User = Depends(get_admin_user),
) -> None:
    department = await session.get(Department, department_id)
    if department is None:
        raise NotFoundError("部门不存在")
    in_use = await session.execute(
        select(User.id).where(User.department_id == department_id).limit(1)
    )
    if in_use.scalar_one_or_none() is not None:
        raise ConflictError("仍有账号归属该部门，请先调整账号的部门归属")
    has_child = await session.execute(
        select(Department.id).where(Department.parent_id == department_id).limit(1)
    )
    if has_child.scalar_one_or_none() is not None:
        raise ConflictError("存在下级部门，请先删除或迁移下级部门")
    await session.delete(department)
    await write_audit(
        session,
        actor_id=admin.id,
        action="department.delete",
        resource_type="department",
        resource_id=department_id,
        detail={"code": department.code, "name": department.name},
        ip=_client_ip(request),
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("部门删除失败") from exc


@router.get("/audit-logs", response_model=list[AuditLogOut])
async def list_audit_logs(
    session: DbSession,
    _admin: User = Depends(get_admin_user),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AuditLogOut]:
    rows = await session.execute(
        select(AuditLog, User.username)
        .join(User, User.id == AuditLog.actor_id, isouter=True)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    )
    return [
        AuditLogOut(
            id=log.id,
            created_at=log.created_at,
            actor_username=username,
            action=log.action,
            resource_type=log.resource_type,
            resource_id=log.resource_id,
            detail=log.detail,
            # INET 列驱动返回 IPv4Address/IPv6Address 对象，统一转字符串
            ip=str(log.ip) if log.ip is not None else None,
        )
        for log, username in rows.all()
    ]
