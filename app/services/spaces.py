"""空间的业务逻辑。接口层只做参数解析与响应组装。"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.db.models import Space, SpaceMember, User
from app.db.models.enums import SpaceRole
from app.schemas.space import SpaceCreate, SpaceUpdate
from app.services.audit import write_audit


async def create_space(
    session: AsyncSession, settings: Settings, owner: User, payload: SpaceCreate
) -> Space:
    existing = await session.execute(select(Space.id).where(Space.slug == payload.slug))
    if existing.scalar_one_or_none() is not None:
        raise ConflictError(f"slug 已存在：{payload.slug}")

    space = Space(
        slug=payload.slug,
        name=payload.name,
        description=payload.description,
        is_public=payload.is_public,
        requires_review=payload.requires_review,
        embedding_model=settings.embedding.model,
        embedding_dim=settings.embedding.dim,
        created_by=owner.id,
    )
    session.add(space)
    await session.flush()
    session.add(SpaceMember(space_id=space.id, user_id=owner.id, role=SpaceRole.OWNER))
    await write_audit(
        session,
        actor_id=owner.id,
        action="space.create",
        resource_type="space",
        resource_id=space.id,
    )
    return space


async def update_space(
    session: AsyncSession, actor: User, space: Space, payload: SpaceUpdate
) -> Space:
    changed: dict[str, Any] = {}
    for field_name in ("name", "description", "is_public", "requires_review"):
        value = getattr(payload, field_name)
        if value is not None:
            changed[field_name] = getattr(space, field_name)
            setattr(space, field_name, value)
    for field_name in ("chunking_config", "retrieval_config"):
        value = getattr(payload, field_name)
        if value is not None:
            changed[field_name] = getattr(space, field_name)
            setattr(space, field_name, value)
    if changed:
        await write_audit(
            session,
            actor_id=actor.id,
            action="space.update",
            resource_type="space",
            resource_id=space.id,
            detail={"before": changed},
        )
    return space


async def delete_space(session: AsyncSession, actor: User, space: Space) -> None:
    await write_audit(
        session,
        actor_id=actor.id,
        action="space.delete",
        resource_type="space",
        resource_id=space.id,
    )
    # documents、chunks、space_members 由数据库级联删除
    await session.delete(space)


async def list_members(
    session: AsyncSession, space_id: uuid.UUID
) -> list[tuple[SpaceMember, User]]:
    result = await session.execute(
        select(SpaceMember, User)
        .join(User, User.id == SpaceMember.user_id)
        .where(SpaceMember.space_id == space_id)
        .order_by(SpaceMember.created_at)
    )
    return list(result.all())


async def add_member(
    session: AsyncSession, actor: User, space: Space, user_id: uuid.UUID, role: SpaceRole
) -> SpaceMember:
    target = await session.get(User, user_id)
    if target is None:
        raise NotFoundError("用户不存在")
    existing = await session.execute(
        select(SpaceMember).where(SpaceMember.space_id == space.id, SpaceMember.user_id == user_id)
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("该用户已是空间成员")
    member = SpaceMember(space_id=space.id, user_id=user_id, role=role)
    session.add(member)
    await write_audit(
        session,
        actor_id=actor.id,
        action="space.member_change",
        resource_type="space",
        resource_id=space.id,
        detail={"user_id": str(user_id), "role": None, "new_role": role.value},
    )
    return member


async def update_member(
    session: AsyncSession,
    actor: User,
    space: Space,
    user_id: uuid.UUID,
    new_role: SpaceRole,
) -> SpaceMember:
    member = await _get_member_or_404(session, space.id, user_id)
    old_role = member.role
    if old_role == SpaceRole.OWNER and new_role != SpaceRole.OWNER:
        await _ensure_other_owner_exists(session, space.id, user_id)
    member.role = new_role
    await write_audit(
        session,
        actor_id=actor.id,
        action="space.member_change",
        resource_type="space",
        resource_id=space.id,
        detail={"user_id": str(user_id), "role": old_role.value, "new_role": new_role.value},
    )
    return member


async def remove_member(
    session: AsyncSession, actor: User, space: Space, user_id: uuid.UUID
) -> None:
    member = await _get_member_or_404(session, space.id, user_id)
    if member.role == SpaceRole.OWNER:
        await _ensure_other_owner_exists(session, space.id, user_id)
    await write_audit(
        session,
        actor_id=actor.id,
        action="space.member_change",
        resource_type="space",
        resource_id=space.id,
        detail={"user_id": str(user_id), "role": member.role.value, "new_role": None},
    )
    await session.delete(member)


async def _get_member_or_404(
    session: AsyncSession, space_id: uuid.UUID, user_id: uuid.UUID
) -> SpaceMember:
    result = await session.execute(
        select(SpaceMember).where(SpaceMember.space_id == space_id, SpaceMember.user_id == user_id)
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise NotFoundError("该用户不是空间成员")
    return member


async def _ensure_other_owner_exists(
    session: AsyncSession, space_id: uuid.UUID, exclude_user_id: uuid.UUID
) -> None:
    # 空间必须始终保留一名 owner，否则会失去管理入口
    result = await session.execute(
        select(SpaceMember.user_id).where(
            SpaceMember.space_id == space_id,
            SpaceMember.role == SpaceRole.OWNER,
            SpaceMember.user_id != exclude_user_id,
        )
    )
    if result.scalar_one_or_none() is None:
        raise BadRequestError("空间至少需要保留一名 owner")
