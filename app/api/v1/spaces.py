"""空间与成员接口。角色校验通过依赖注入完成。"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, require_role
from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.db.models import Space, User
from app.db.models.enums import SpaceRole
from app.schemas.space import (
    MemberAddRequest,
    MemberResponse,
    MemberUpdateRequest,
    SpaceCreate,
    SpaceResponse,
    SpaceUpdate,
)
from app.services import spaces as space_service
from app.services.acl import SpaceAccess, load_access_scope

router = APIRouter(prefix="/spaces", tags=["spaces"])

ViewerAccess = Annotated[SpaceAccess, Depends(require_role(SpaceRole.VIEWER))]
OwnerAccess = Annotated[SpaceAccess, Depends(require_role(SpaceRole.OWNER))]


async def _get_space_or_404(session: DbSession, space_id: uuid.UUID) -> Space:
    space = await session.get(Space, space_id)
    if space is None:
        raise NotFoundError("空间不存在")
    return space


def _member_response(user: User, role: SpaceRole) -> MemberResponse:
    return MemberResponse(
        user_id=user.id, username=user.username, display_name=user.display_name, role=role
    )


@router.post("", response_model=SpaceResponse, status_code=201)
async def create_space(
    payload: SpaceCreate, current_user: CurrentUser, session: DbSession
) -> SpaceResponse:
    space = await space_service.create_space(session, get_settings(), current_user, payload)
    await session.commit()
    return SpaceResponse.model_validate(space)


@router.get("", response_model=list[SpaceResponse])
async def list_spaces(current_user: CurrentUser, session: DbSession) -> list[SpaceResponse]:
    scope = await load_access_scope(session, current_user)
    result = await session.execute(
        select(Space).where(Space.id.in_(scope.space_roles.keys())).order_by(Space.created_at)
    )
    return [SpaceResponse.model_validate(space) for space in result.scalars()]


@router.get("/{space_id}", response_model=SpaceResponse)
async def get_space(access: ViewerAccess, session: DbSession) -> SpaceResponse:
    space = await _get_space_or_404(session, access.space_id)
    return SpaceResponse.model_validate(space)


@router.patch("/{space_id}", response_model=SpaceResponse)
async def update_space(
    payload: SpaceUpdate, access: OwnerAccess, current_user: CurrentUser, session: DbSession
) -> SpaceResponse:
    space = await _get_space_or_404(session, access.space_id)
    space = await space_service.update_space(session, current_user, space, payload)
    await session.commit()
    return SpaceResponse.model_validate(space)


@router.delete("/{space_id}", status_code=204)
async def delete_space(
    access: OwnerAccess, current_user: CurrentUser, session: DbSession
) -> Response:
    space = await _get_space_or_404(session, access.space_id)
    await space_service.delete_space(session, current_user, space)
    await session.commit()
    return Response(status_code=204)


@router.get("/{space_id}/members", response_model=list[MemberResponse])
async def list_members(access: ViewerAccess, session: DbSession) -> list[MemberResponse]:
    pairs = await space_service.list_members(session, access.space_id)
    return [_member_response(user, member.role) for member, user in pairs]


@router.post("/{space_id}/members", response_model=MemberResponse, status_code=201)
async def add_member(
    payload: MemberAddRequest,
    access: OwnerAccess,
    current_user: CurrentUser,
    session: DbSession,
) -> MemberResponse:
    space = await _get_space_or_404(session, access.space_id)
    await space_service.add_member(session, current_user, space, payload.user_id, payload.role)
    await session.commit()
    target = await session.get(User, payload.user_id)
    assert target is not None  # add_member 内部已校验用户存在
    return _member_response(target, payload.role)


@router.patch("/{space_id}/members/{user_id}", response_model=MemberResponse)
async def update_member(
    payload: MemberUpdateRequest,
    user_id: uuid.UUID,
    access: OwnerAccess,
    current_user: CurrentUser,
    session: DbSession,
) -> MemberResponse:
    space = await _get_space_or_404(session, access.space_id)
    member = await space_service.update_member(session, current_user, space, user_id, payload.role)
    await session.commit()
    target = await session.get(User, user_id)
    assert target is not None
    return _member_response(target, member.role)


@router.delete("/{space_id}/members/{user_id}", status_code=204)
async def remove_member(
    user_id: uuid.UUID,
    access: OwnerAccess,
    current_user: CurrentUser,
    session: DbSession,
) -> Response:
    space = await _get_space_or_404(session, access.space_id)
    await space_service.remove_member(session, current_user, space, user_id)
    await session.commit()
    return Response(status_code=204)


@router.get("/{space_id}/user-lookup")
async def lookup_user_for_space(
    username: str,
    access: OwnerAccess,
    session: DbSession,
) -> dict[str, str]:
    """空间 Owner 添加成员前按用户名查找账号（普通成员无权枚举用户，故收窄为精确查询）。"""
    row = await session.execute(
        select(User.id, User.username, User.display_name).where(User.username == username)
    )
    user = row.first()
    if user is None:
        raise NotFoundError(f"用户 {username} 不存在")
    return {"id": str(user.id), "username": user.username, "display_name": user.display_name}
