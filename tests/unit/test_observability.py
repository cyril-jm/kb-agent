"""观测层的单元测试：未配置 Langfuse 时全部退化为安全空操作。"""

import uuid

import pytest

from app.core.config import LangfuseSettings, Settings
from app.core.observability import (
    build_callbacks,
    init_langfuse,
    record_turn_scores,
    shutdown_langfuse,
    span,
    trace_attributes,
)


def test_unconfigured_noops(monkeypatch: pytest.MonkeyPatch) -> None:
    # init_langfuse 的初始化是进程级全局状态；integration 测试可能已经用
    # 真实 .env 初始化过，这里强制回到未初始化态，保证与执行顺序无关。
    monkeypatch.setattr("app.core.observability._client_ready", False)
    settings = Settings(langfuse=LangfuseSettings(public_key="", secret_key=""))
    init_langfuse(settings)  # 不应抛错，也不应初始化客户端

    assert build_callbacks(uuid.uuid4().hex, uuid.uuid4()) == []
    with trace_attributes("s", "u", ["chat"], "chat_turn", {}) as cm:
        assert cm is None
    with span("rerank") as s:
        s.update(input={}, output={})  # 空对象上的 update 必须安全
    record_turn_scores(uuid.uuid4().hex, {"intent": "kb_qa", "answer": "[C1]"})
    shutdown_langfuse()  # 未初始化时静默返回


def test_citation_valid_scoring() -> None:
    from app.core.observability import _citation_valid

    assert _citation_valid({"answer": "见 [C1]", "citations": [{"index": 1}]}) == 1.0
    assert _citation_valid({"answer": "见 [C3]", "citations": [{"index": 1}]}) == 0.0
    assert _citation_valid({"answer": "无引用", "citations": []}) == 1.0
