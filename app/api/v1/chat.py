"""会话与问答接口。发送消息以 SSE 流式返回。"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from langchain_core.messages import HumanMessage
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DbSession, get_services
from app.core.config import Settings
from app.core.container import Services, thread_config
from app.core.exceptions import NotFoundError, ServiceUnavailableError
from app.core.observability import build_callbacks, record_turn_scores, trace_attributes
from app.db.models import ChatSession, ChatTurn
from app.db.models.enums import FinishReason
from app.graph.prompts import PROMPT_VERSION
from app.graph.state import TurnContext
from app.graph.streaming import stream_turn
from app.schemas.chat import (
    ChatMessageRequest,
    ChatSessionCreate,
    ChatSessionOut,
    ChatSessionRename,
    ChatTurnOut,
    FeedbackRequest,
)
from app.services import chat as chat_service
from app.services.acl import AccessScope, load_access_scope

router = APIRouter(prefix="/chat", tags=["chat"])

ServicesDep = Annotated[Services, Depends(get_services)]


@router.post("/sessions", response_model=ChatSessionOut, status_code=201)
async def create_session(
    payload: ChatSessionCreate, current_user: CurrentUser, session: DbSession
) -> ChatSessionOut:
    scope = await load_access_scope(session, current_user)
    chat = await chat_service.create_chat_session(session, scope, current_user.id, payload)
    return ChatSessionOut.model_validate(chat)


@router.get("/sessions", response_model=list[ChatSessionOut])
async def list_sessions(current_user: CurrentUser, session: DbSession) -> list[ChatSessionOut]:
    result = await session.execute(
        select(ChatSession)
        .where(ChatSession.user_id == current_user.id)
        .order_by(ChatSession.last_message_at.desc())
    )
    return [ChatSessionOut.model_validate(chat) for chat in result.scalars()]


@router.get("/sessions/{session_id}", response_model=ChatSessionOut)
async def get_session(
    session_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> ChatSessionOut:
    chat = await chat_service.get_session_or_404(session, current_user.id, session_id)
    return ChatSessionOut.model_validate(chat)


@router.patch("/sessions/{session_id}", response_model=ChatSessionOut)
async def rename_session(
    session_id: uuid.UUID,
    payload: ChatSessionRename,
    current_user: CurrentUser,
    session: DbSession,
) -> ChatSessionOut:
    chat = await chat_service.get_session_or_404(session, current_user.id, session_id)
    chat.title = payload.title
    session.add(chat)
    await session.commit()
    return ChatSessionOut.model_validate(chat)


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(
    session_id: uuid.UUID,
    current_user: CurrentUser,
    session: DbSession,
    services: ServicesDep,
) -> None:
    chat = await chat_service.get_session_or_404(session, current_user.id, session_id)
    # 检查点数据与会话一起删除
    if services.checkpointer is not None:
        await services.checkpointer.adelete_thread(str(session_id))
    await session.execute(delete(ChatTurn).where(ChatTurn.session_id == session_id))
    await session.delete(chat)
    await session.commit()


@router.get("/sessions/{session_id}/turns", response_model=list[ChatTurnOut])
async def list_turns(
    session_id: uuid.UUID, current_user: CurrentUser, session: DbSession
) -> list[ChatTurnOut]:
    await chat_service.get_session_or_404(session, current_user.id, session_id)
    result = await session.execute(
        select(ChatTurn).where(ChatTurn.session_id == session_id).order_by(ChatTurn.created_at)
    )
    return [ChatTurnOut.model_validate(turn) for turn in result.scalars()]


@dataclass
class PreppedTurn:
    """SSE 流开始前准备好的上下文。"""

    services: Services
    chat: ChatSession
    session_id: uuid.UUID
    turn: ChatTurn
    trace_id: str
    scope: AccessScope
    space_ids: list[uuid.UUID]
    db: AsyncSession
    content: str
    user_id: uuid.UUID


async def _prepare_turn(
    session_id: uuid.UUID,
    payload: ChatMessageRequest,
    current_user: CurrentUser,
    session: DbSession,
    services: ServicesDep,
) -> PreppedTurn:
    if services.graph is None:
        raise ServiceUnavailableError("问答服务未就绪")
    chat = await chat_service.get_session_or_404(session, current_user.id, session_id)
    await chat_service.ensure_no_running_turn(session, session_id)
    scope = await load_access_scope(session, current_user)
    space_ids = await chat_service.visible_space_ids(scope, chat.space_ids)

    trace_id = uuid.uuid4().hex
    turn = ChatTurn(
        session_id=session_id,
        trace_id=trace_id,
        user_message=payload.content,
        assistant_message="",
        intent="",
        finish_reason=FinishReason.RUNNING,
        retrieval_rounds=0,
        search_queries=[],
        retrieved_chunk_ids=[],
        citations=[],
        degraded=[],
        created_at=datetime.now(UTC),
    )
    session.add(turn)
    # running 状态先落库，作为会话级并发锁
    await session.commit()
    return PreppedTurn(
        services=services,
        chat=chat,
        session_id=session_id,
        turn=turn,
        trace_id=trace_id,
        scope=scope,
        space_ids=space_ids,
        content=payload.content,
        user_id=current_user.id,
        db=session,
    )


@router.post(
    "/sessions/{session_id}/messages",
    response_class=EventSourceResponse,
    response_model=None,
)
async def send_message(
    prepped: Annotated[PreppedTurn, Depends(_prepare_turn)],
    request: Request,
) -> AsyncIterator[ServerSentEvent]:
    # 校验与轮次创建都在依赖里完成（流开始之前，错误才能转成正常响应）
    services = prepped.services
    chat = prepped.chat
    session_id = prepped.session_id
    turn = prepped.turn
    trace_id = prepped.trace_id
    session = prepped.db

    turn_context: TurnContext = {
        "services": services,
        "scope": prepped.scope,
        "session_id": str(session_id),
        "turn_id": str(turn.id),
        "trace_id": trace_id,
        "space_ids": [str(sid) for sid in prepped.space_ids],
    }
    turn_input: dict[str, Any] = {
        "question": prepped.content,
        "messages": [HumanMessage(content=prepped.content)],
        "retrieval_round": 0,
    }
    callbacks = build_callbacks(trace_id, prepped.user_id)
    config = thread_config(services, session_id, callbacks)
    settings: Settings = services.settings
    request_id = getattr(request.state, "request_id", "")

    async def event_stream() -> AsyncIterator[ServerSentEvent]:
        outcome: dict[str, Any] = {}
        answer_parts: list[str] = []
        started = time.perf_counter()
        first_token_ms: int | None = None
        finish_reason = "error"
        # trace 属性包住整个图的运行：只对作用范围内新建的 trace 生效
        with trace_attributes(
            session_id=str(session_id),
            user_id=str(prepped.user_id),
            tags=["chat"],
            trace_name="chat_turn",
            metadata={
                "kb.prompt_version": PROMPT_VERSION,
                "kb.space_count": len(prepped.space_ids),
                "kb.rerank_model": services.retriever.rerank_model,
            },
        ):
            yield ServerSentEvent(
                event="meta",
                data={
                    "turn_id": str(turn.id),
                    "session_id": str(session_id),
                    "trace_id": trace_id,
                },
            )
            try:
                async with asyncio.timeout(settings.agent.turn_timeout_s):
                    async for event in stream_turn(
                        services.graph, turn_input, turn_context, config, outcome
                    ):
                        if event.event == "token" and first_token_ms is None:
                            first_token_ms = int((time.perf_counter() - started) * 1000)
                        if event.event == "token" and isinstance(event.data, dict):
                            answer_parts.append(str(event.data.get("text", "")))
                        yield event
                finish_reason = str(outcome.get("finish_reason", "stop"))
            except TimeoutError:
                finish_reason = "error"
                yield ServerSentEvent(
                    event="error",
                    data={
                        "code": "TURN_TIMEOUT",
                        "message": "单轮问答超时，请稍后重试",
                        "request_id": request_id,
                    },
                )
            except (asyncio.CancelledError, GeneratorExit):
                # 客户端断开：保留已生成的部分回答
                finish_reason = "cancelled"
                _finalize_turn(
                    session,
                    turn,
                    outcome,
                    answer_parts,
                    finish_reason,
                    started,
                    first_token_ms,
                    chat,
                )
                await _commit_safely(session)
                raise
            except Exception as exc:
                finish_reason = "error"
                outcome.setdefault("answer", "")
                yield ServerSentEvent(
                    event="error",
                    data={"code": "INTERNAL", "message": str(exc)[:200], "request_id": request_id},
                )
            finally:
                if finish_reason != "cancelled":
                    _finalize_turn(
                        session,
                        turn,
                        outcome,
                        answer_parts,
                        finish_reason,
                        started,
                        first_token_ms,
                        chat,
                    )
                    await _commit_safely(session)
            if finish_reason != "cancelled":
                # 结果类属性以评分形式记到 trace 上，便于在 Langfuse 里按值筛选
                record_turn_scores(trace_id, outcome)
                latency_ms = int((time.perf_counter() - started) * 1000)
                yield ServerSentEvent(
                    event="done",
                    data={
                        "turn_id": str(turn.id),
                        "finish_reason": finish_reason,
                        "answer": str(outcome.get("answer", "")),
                        "citations": list(outcome.get("citations", [])),
                        "usage": {
                            "prompt_tokens": int(outcome.get("prompt_tokens", 0)),
                            "completion_tokens": int(outcome.get("completion_tokens", 0)),
                        },
                        "first_token_ms": first_token_ms,
                        "latency_ms": latency_ms,
                        "rounds": int(outcome.get("retrieval_round", 0)),
                    },
                )

    # 端点本身是异步生成器：FastAPI 检测到 yield 语义后按 SSE 流处理
    async for sse_event in event_stream():
        yield sse_event


def _finalize_turn(
    session: AsyncSession,
    turn: ChatTurn,
    outcome: dict[str, Any],
    answer_parts: list[str],
    finish_reason: str,
    started: float,
    first_token_ms: int | None,
    chat: ChatSession,
) -> None:
    from app.graph.state import parse_finish_reason

    answer = str(outcome.get("answer", "")) or "".join(answer_parts)
    turn.assistant_message = answer
    turn.intent = str(outcome.get("intent", ""))
    turn.finish_reason = FinishReason(parse_finish_reason(finish_reason))
    turn.retrieval_rounds = int(outcome.get("retrieval_round", 0))
    turn.search_queries = list(outcome.get("search_queries", []))
    turn.retrieved_chunk_ids = [
        hit["chunk_id"] for hit in outcome.get("candidates", []) if isinstance(hit, dict)
    ]
    turn.citations = list(outcome.get("citations", []))
    turn.degraded = list(outcome.get("degraded", []))
    turn.prompt_tokens = int(outcome.get("prompt_tokens", 0))
    turn.completion_tokens = int(outcome.get("completion_tokens", 0))
    turn.first_token_ms = first_token_ms
    turn.latency_ms = int((time.perf_counter() - started) * 1000)
    session.add(turn)
    chat.last_message_at = datetime.now(UTC)
    # 标题默认取第一个问题的前 30 个字
    if chat.title in ("", "新会话") and turn.user_message:
        chat.title = turn.user_message[:30]
    session.add(chat)


async def _commit_safely(session: AsyncSession) -> None:
    try:
        await session.commit()
    except Exception:
        # 断开或超时场景下提交失败不应掩盖原始错误
        await session.rollback()


@router.post("/turns/{turn_id}/feedback", response_model=ChatTurnOut)
async def submit_feedback(
    turn_id: uuid.UUID,
    payload: FeedbackRequest,
    current_user: CurrentUser,
    session: DbSession,
    services: ServicesDep,
) -> ChatTurnOut:
    result = await session.execute(
        select(ChatTurn, ChatSession)
        .join(ChatSession, ChatSession.id == ChatTurn.session_id)
        .where(ChatTurn.id == turn_id, ChatSession.user_id == current_user.id)
    )
    row = result.first()
    if row is None:
        raise NotFoundError("轮次不存在")
    turn, _chat_session = row
    turn.feedback = payload.score
    turn.feedback_comment = payload.comment
    session.add(turn)
    await session.commit()

    # 回写为 Langfuse 评分（未配置时静默跳过）
    try:
        from langfuse import get_client

        langfuse = get_client()
        langfuse.create_score(
            trace_id=turn.trace_id, name="user_feedback", value=1 if payload.score == "up" else -1
        )
    except Exception:
        pass
    _ = services
    return ChatTurnOut.model_validate(turn)
