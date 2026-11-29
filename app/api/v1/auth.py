"""认证接口：登录、当前用户。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError
from app.core.security import create_access_token, verify_password
from app.db.models import Department, SpaceMember, User
from app.schemas.auth import CurrentUserResponse, DepartmentBrief, SpaceRoleBrief, TokenResponse
from app.services.audit import write_audit

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: DbSession,
    request: Request,
) -> TokenResponse:
    result = await session.execute(select(User).where(User.username == form.username))
    user = result.scalar_one_or_none()
    # 登录失败时不区分"用户不存在"和"密码错误"，避免账号枚举
    if (
        user is None
        or not user.is_active
        or not verify_password(form.password, user.hashed_password)
    ):
        raise UnauthorizedError("用户名或密码错误")

    settings = get_settings()
    token = create_access_token(
        user.id, settings.app.secret_key, settings.app.access_token_expire_minutes
    )
    await write_audit(
        session,
        actor_id=user.id,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        ip=request.client.host if request.client else None,
    )
    await session.commit()
    return TokenResponse(
        access_token=token, expires_in=settings.app.access_token_expire_minutes * 60
    )


@router.get("/me", response_model=CurrentUserResponse)
async def me(current_user: CurrentUser, session: DbSession) -> CurrentUserResponse:
    department: DepartmentBrief | None = None
    if current_user.department_id is not None:
        dept = await session.get(Department, current_user.department_id)
        if dept is not None:
            department = DepartmentBrief(id=dept.id, code=dept.code, name=dept.name)

    member_rows = await session.execute(
        select(SpaceMember.space_id, SpaceMember.role).where(SpaceMember.user_id == current_user.id)
    )
    space_roles = [
        SpaceRoleBrief(space_id=space_id, role=role.value) for space_id, role in member_rows.all()
    ]

    return CurrentUserResponse(
        id=current_user.id,
        username=current_user.username,
        display_name=current_user.display_name,
        department=department,
        max_clearance=current_user.max_clearance,
        is_superuser=current_user.is_superuser,
        space_roles=space_roles,
    )
