"""Langfuse 接入：每轮问答一个 trace，未配置时全部助手函数退化为空操作。

初始化在进程内只做一次（main 的 lifespan）；之后一律通过 get_client() 取同一实例。
"""

import uuid
from contextlib import AbstractContextManager, nullcontext
from types import TracebackType
from typing import Any, cast

import structlog

from app.core.config import Settings
from app.graph.prompts import PROMPT_VERSION

logger = structlog.get_logger(__name__)

_client_ready = False


def init_langfuse(settings: Settings) -> None:
    """按配置初始化 Langfuse 客户端；未填 key 时跳过，所有观测函数自动变为空操作。"""
    global _client_ready
    if not (settings.langfuse.public_key and settings.langfuse.secret_key):
        logger.info("langfuse_disabled", reason="keys_not_configured")
        return
    try:
        from langfuse import Langfuse

        Langfuse(
            public_key=settings.langfuse.public_key,
            secret_key=settings.langfuse.secret_key,
            host=settings.langfuse.host,
            tracing_enabled=settings.langfuse.tracing_enabled,
            environment=settings.langfuse.environment,
        )
        _client_ready = True
        logger.info("langfuse_ready", host=settings.langfuse.host)
    except Exception as exc:
        logger.warning("langfuse_init_failed", error=str(exc))


def lf_enabled() -> bool:
    if not _client_ready:
        return False
    try:
        from langfuse import get_client

        client = get_client()
        return client is not None and bool(getattr(client, "tracing_enabled", True))
    except Exception:
        return False


def build_callbacks(trace_id: str, user_id: uuid.UUID) -> list[Any]:
    """构造 LangChain 回调；trace_id 由服务端生成，保证与 chat_turns 对得上。"""
    if not lf_enabled():
        return []
    try:
        from langfuse.langchain import CallbackHandler

        _ = user_id, PROMPT_VERSION  # 版本与用户在 trace 属性里另行记录
        handler = CallbackHandler(trace_context={"trace_id": trace_id})
        return [handler]
    except Exception as exc:
        logger.warning("langfuse_callback_failed", error=str(exc))
        return []


class _NullSpan:
    """未启用时的替身：span.update 调用安全落地为空。"""

    def update(self, *args: Any, **kwargs: Any) -> None:
        return None

    set_attributes = update


_NULL_SPAN = _NullSpan()


class _SpanContext:
    """span() 的上下文管理器：Langfuse 可用时 yield 真实观测，否则 yield 空对象。"""

    def __init__(self, name: str, as_type: str) -> None:
        self._name = name
        self._as_type = as_type
        self._inner: AbstractContextManager[Any] = nullcontext(None)

    def __enter__(self) -> Any:
        if not lf_enabled():
            return _NULL_SPAN
        try:
            from langfuse import get_client

            self._inner = get_client().start_as_current_observation(
                as_type=cast("Any", self._as_type), name=self._name
            )
            span_obj = self._inner.__enter__()
            return span_obj if span_obj is not None else _NULL_SPAN
        except Exception as exc:
            logger.warning("langfuse_span_failed", name=self._name, error=str(exc))
            self._inner = nullcontext(None)
            return _NULL_SPAN

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._inner.__exit__(exc_type, exc, tb)


def span(name: str, as_type: str = "span") -> AbstractContextManager[Any]:
    """自定义观测；未配置 Langfuse 时退化为可安全调用的空对象。"""
    return _SpanContext(name, as_type)


def trace_attributes(
    session_id: str,
    user_id: str,
    tags: list[str],
    trace_name: str,
    metadata: dict[str, Any],
) -> AbstractContextManager[Any]:
    """trace 属性（会话、用户、标签、名称与开始时已知的 metadata）。

    只对作用范围内新建的 trace 生效，所以要包住根 trace 的创建（整个图的运行）。
    """
    if not lf_enabled():
        return nullcontext(None)
    try:
        from langfuse import propagate_attributes

        return propagate_attributes(
            session_id=session_id,
            user_id=user_id,
            tags=tags,
            trace_name=trace_name,
            metadata=metadata,
        )
    except Exception as exc:
        logger.warning("langfuse_attributes_failed", error=str(exc))
        return nullcontext(None)


def record_turn_scores(trace_id: str, outcome: dict[str, Any]) -> None:
    """轮结束后的结果类评分：intent、finish_reason、retrieval_rounds、citation_valid。"""
    if not lf_enabled():
        return
    try:
        from langfuse import get_client

        client = get_client()
        intent = str(outcome.get("intent", ""))
        if intent:
            client.create_score(trace_id=trace_id, name="intent", value=intent)
        client.create_score(
            trace_id=trace_id, name="finish_reason", value=str(outcome.get("finish_reason", ""))
        )
        client.create_score(
            trace_id=trace_id,
            name="retrieval_rounds",
            value=float(outcome.get("retrieval_round", 0)),
        )
        client.create_score(
            trace_id=trace_id, name="citation_valid", value=_citation_valid(outcome)
        )
    except Exception as exc:
        logger.warning("langfuse_score_failed", trace_id=trace_id, error=str(exc))


def _citation_valid(outcome: dict[str, Any]) -> float:
    """回答里的 [Cn] 标记全部对应真实候选记 1，否则 0。"""
    import re

    answer = str(outcome.get("answer", ""))
    valid = {
        int(c["index"])
        for c in outcome.get("citations", [])
        if isinstance(c, dict) and "index" in c
    }
    for raw in re.findall(r"\[C(\d+)\]", answer):
        if int(raw) not in valid:
            return 0.0
    return 1.0


def shutdown_langfuse() -> None:
    """事件在后台批量发送，进程退出前必须 flush，否则最后一批会丢。"""
    if not _client_ready:
        return
    try:
        from langfuse import get_client

        get_client().shutdown()
    except Exception as exc:
        logger.warning("langfuse_shutdown_failed", error=str(exc))
