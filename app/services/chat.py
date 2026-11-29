"""会话的业务逻辑。会话只对创建者开放，与其他角色无关。"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.db.models import ChatSession, ChatTurn
from app.db.models.enums import FinishReason
from app.schemas.chat import ChatSessionCreate
from app.services.acl import AccessScope


async def create_chat_session(
    session: AsyncSession, scope: AccessScope, user_id: uuid.UUID, payload: ChatSessionCreate
) -> ChatSession:
    if not scope.principal.is_superuser:
        for space_id in payload.space_ids:
            if scope.role_of(space_id) is None:
                raise ForbiddenError("没有该空间的访问权")
    chat = ChatSession(
        user_id=user_id,
        title=payload.title or "新会话",
        space_ids=list(payload.space_ids),
        last_message_at=datetime.now(UTC),
    )
    session.add(chat)
    await session.commit()
    return chat


async def get_session_or_404(
    session: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID
) -> ChatSession:
    chat = await session.get(ChatSession, session_id)
    if chat is None or chat.user_id != user_id:
        # 不区分不存在与无权，避免会话 id 探测
        raise NotFoundError("会话不存在")
    return chat


async def ensure_no_running_turn(session: AsyncSession, session_id: uuid.UUID) -> None:
    # 同一会话串行：已有进行中的轮次时拒绝，避免并发写同一个线程的检查点
    result = await session.execute(
        select(ChatTurn.id).where(
            ChatTurn.session_id == session_id,
            ChatTurn.finish_reason == FinishReason.RUNNING,
        )
    )
    if result.first() is not None:
        raise ConflictError("该会话已有一轮问答正在进行")


async def visible_space_ids(
    scope: AccessScope, session_space_ids: Iterable[uuid.UUID]
) -> list[uuid.UUID]:
    """每轮权限重算：与创建时选定的空间取交集，权限被收回后下一轮立即生效。"""
    return [sid for sid in session_space_ids if scope.role_of(sid) is not None]
