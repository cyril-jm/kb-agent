"""图的事件流转成 SSE 事件。

custom 模式承载节点推送的过程事件与 token；updates 模式只在服务端使用，
从中汇总最终回答、引用、结束原因等，用于写 chat_turns 和拼 done 事件。
"""

from collections.abc import AsyncIterator
from typing import Any

from fastapi.sse import ServerSentEvent

from app.graph.state import TurnContext


async def stream_turn(
    graph: Any,
    turn_input: dict[str, Any],
    turn_context: TurnContext,
    config: dict[str, Any],
    outcome: dict[str, Any],
) -> AsyncIterator[ServerSentEvent]:
    async for mode, payload in graph.astream(
        turn_input,
        config,
        context=turn_context,
        stream_mode=["custom", "updates"],
    ):
        if mode == "custom":
            event_type = str(payload.get("type", "status"))
            # FastAPI 的 SSE 会对 data 再做一次 JSON 序列化，这里必须传对象
            yield ServerSentEvent(event=event_type, data=payload)
        else:  # updates
            for values in payload.values():
                if isinstance(values, dict):
                    outcome.update(values)
