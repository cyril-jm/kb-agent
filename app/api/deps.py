"""公共依赖：当前用户、空间角色校验等可注入的请求级依赖。"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.container import Services
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token
from app.db.models import User
from app.db.models.enums import SpaceRole
from app.db.session import get_session
from app.rag.retriever import HybridRetriever
from app.services.acl import SpaceAccess, load_access_scope
from app.services.storage import ObjectStorage

_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

_ROLE_RANK: dict[SpaceRole, int] = {SpaceRole.VIEWER: 0, SpaceRole.EDITOR: 1, SpaceRole.OWNER: 2}

DbSession = Annotated[AsyncSession, Depends(get_session)]


def get_storage(request: Request) -> ObjectStorage:
    storage: ObjectStorage = request.app.state.storage
    return storage


Storage = Annotated[ObjectStorage, Depends(get_storage)]


def get_retriever(request: Request) -> HybridRetriever:
    retriever: HybridRetriever = request.app.state.retriever
    return retriever


Retriever = Annotated[HybridRetriever, Depends(get_retriever)]


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


async def get_current_user(
    token: Annotated[str, Depends(_oauth2_scheme)],
    session: DbSession,
) -> User:
    user_id = decode_access_token(token, get_settings().app.secret_key)
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("登录状态无效")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(min_role: SpaceRole) -> Callable[..., Awaitable[SpaceAccess]]:
    async def require_space_role(
        space_id: uuid.UUID,
        current_user: CurrentUser,
        session: DbSession,
    ) -> SpaceAccess:
        scope = await load_access_scope(session, current_user)
        role = scope.role_of(space_id)
        if role is None:
            raise ForbiddenError("没有该空间的访问权")
        if _ROLE_RANK[role] < _ROLE_RANK[min_role]:
            raise ForbiddenError(f"需要该空间的 {min_role.value} 角色")
        return SpaceAccess(space_id=space_id, role=role)

    return require_space_role


def require_space_role(
    space_id: uuid.UUID, min_role: SpaceRole
) -> Callable[..., Awaitable[SpaceAccess]]:
    """带显式 space_id 的变体，供非路由场景复用。"""

    async def _check(current_user: CurrentUser, session: DbSession) -> SpaceAccess:
        scope = await load_access_scope(session, current_user)
        role = scope.role_of(space_id)
        if role is None:
            raise ForbiddenError("没有该空间的访问权")
        if _ROLE_RANK[role] < _ROLE_RANK[min_role]:
            raise ForbiddenError(f"需要该空间的 {min_role.value} 角色")
        return SpaceAccess(space_id=space_id, role=role)

    return _check
