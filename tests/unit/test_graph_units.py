"""问答图纯逻辑的单元测试：引用解析、上下文预算、历史窗口、条件边。"""

import uuid
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage

from app.graph.citations import extract_citations
from app.graph.context import build_context_block, history_window
from app.graph.state import SearchHit


def _hit(index: int, content: str = "正文内容") -> SearchHit:
    return SearchHit(
        index=index,
        chunk_id=str(uuid.uuid4()),
        document_id=str(uuid.uuid4()),
        title=f"文档{index}",
        file_name=f"文档{index}.md",
        heading_path=[f"文档{index}", "第一章"],
        page_start=1,
        page_end=1,
        content=content,
    )


def test_citations_keep_only_referenced_in_order() -> None:
    candidates = [_hit(1), _hit(2), _hit(3)]
    cleaned, citations = extract_citations("结论 A[C2]。结论 B[C1]。", candidates)
    assert cleaned == "结论 A[C2]。结论 B[C1]。"
    assert [c["index"] for c in citations] == [2, 1]
    # 未被引用的 3 不出现在引用里
    assert all(c["index"] != 3 for c in citations)


def test_citations_strip_invalid_markers() -> None:
    candidates = [_hit(1)]
    cleaned, citations = extract_citations("回答[C1]，还有编造的[C9]。", candidates)
    assert "[C9]" not in cleaned
    assert "[C1]" in cleaned
    assert len(citations) == 1


def test_citations_dedupe_repeated_markers() -> None:
    candidates = [_hit(1), _hit(2)]
    _cleaned, citations = extract_citations("先[C1]后[C2]再[C1]。", candidates)
    assert [c["index"] for c in citations] == [1, 2]


def test_context_block_budget_drops_tail() -> None:
    candidates = [_hit(i, content="字" * 200) for i in range(1, 6)]
    block = build_context_block(candidates, max_chars=500)
    # 预算内放不下五块：靠后的块被丢弃
    assert "[C1]" in block
    assert "[C5]" not in block


def test_history_window_keeps_latest() -> None:
    messages = [HumanMessage(content=f"消息{i}") for i in range(10)]
    messages.append(AIMessage(content="回答"))
    window = history_window(messages, 12)
    assert len(window) == 11
    window = history_window(messages, 4)
    assert window[0].content == "消息7"


def test_history_window_disabled_returns_empty() -> None:
    """max_messages=0 表示关闭历史窗口；切片 -0 等于 0，不能退回全量历史。"""
    messages = [HumanMessage(content=f"消息{i}") for i in range(5)]
    assert history_window(messages, 0) == []
    assert history_window(messages, -1) == []


def _runtime(settings: object) -> object:
    return SimpleNamespace(context={"services": SimpleNamespace(settings=settings)})


def test_route_by_intent() -> None:
    from app.graph.nodes import route_by_intent

    assert route_by_intent({"intent": "chitchat"}) == "chitchat"
    assert route_by_intent({"intent": "kb_qa"}) == "kb_qa"
    assert route_by_intent({}) == "kb_qa"


def test_route_after_grade_paths() -> None:
    from app.graph.nodes import route_after_grade

    settings = SimpleNamespace(agent=SimpleNamespace(max_retrieval_rounds=2))
    runtime = _runtime(settings)

    # 切题且有候选 → generate
    state = {
        "grade": {"sufficient": True, "relevant_indexes": [1], "reason": ""},
        "candidates": [_hit(1)],
        "retrieval_round": 1,
    }
    assert route_after_grade(state, runtime) == "generate"

    # 不足且未达轮数上限 → rewrite
    state = {
        "grade": {"sufficient": False, "relevant_indexes": [], "reason": "缺"},
        "candidates": [],
        "retrieval_round": 1,
    }
    assert route_after_grade(state, runtime) == "rewrite"

    # 不足且已达轮数上限 → no_context
    state = {**state, "retrieval_round": 2}
    assert route_after_grade(state, runtime) == "no_context"
