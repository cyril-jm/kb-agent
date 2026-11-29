"""问答图的节点实现。

token 事件统一由节点经 stream writer 推送（custom 模式），
这样真实模型与测试用的脚本假模型走同一条事件通道。
"""

import uuid
from typing import Any

from langgraph.config import get_stream_writer
from langgraph.runtime import Runtime

from app.graph.citations import extract_citations
from app.graph.context import build_context_block, history_window
from app.graph.prompts import load_prompt
from app.graph.state import GradeOutcome, GraphState, SearchHit, TurnContext
from app.rag.retriever import QuerySpec

_NO_CONTEXT_COPY = load_prompt("no_context")


def _services(runtime: Runtime[TurnContext]) -> Any:
    return runtime.context["services"]


def _settings(runtime: Runtime[TurnContext]) -> Any:
    return _services(runtime).settings


async def analyze_query(state: GraphState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    writer = get_stream_writer()
    writer({"type": "status", "stage": "analyze"})
    services = _services(runtime)
    settings = services.settings
    history = history_window(
        list(state.get("messages", []))[:-1], settings.agent.history_max_messages
    )
    analysis = await services.llm.analyze(question=state["question"], history=history)
    if analysis.fallback:
        writer({"type": "status", "stage": "analyze_fallback"})
    writer(
        {
            "type": "analysis",
            "intent": analysis.intent,
            "standalone_question": analysis.standalone_question,
        }
    )
    updates: dict[str, Any] = {
        "intent": analysis.intent,
        "standalone_question": analysis.standalone_question,
        "search_queries": analysis.search_queries,
        # 每轮开始时重置中间产物
        "retrieval_round": 0,
        "candidates": [],
        "grade": None,
        "degraded": [],
        "fallbacks": [],
        "answer": "",
        "citations": [],
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }
    if analysis.fallback:
        updates["fallbacks"] = ["analyze"]
    return updates


async def retrieve(state: GraphState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    writer = get_stream_writer()
    services = _services(runtime)
    settings = services.settings
    retrieval_round = state.get("retrieval_round", 0) + 1
    writer({"type": "status", "stage": "retrieve", "round": retrieval_round})

    queries = state.get("search_queries") or [state["question"]]
    # 原问题对应的查询权重为 1.0，改写出的扩展查询为 0.8
    specs = [
        QuerySpec(text=query, weight=1.0 if i == 0 else 0.8)
        for i, query in enumerate(queries[: settings.agent.max_queries])
    ]
    space_ids = [uuid for uuid in _parse_space_ids(runtime)]
    result = await services.retriever.search(specs, runtime.context["scope"], space_ids)

    candidates: list[SearchHit] = [
        SearchHit(
            index=i + 1,
            chunk_id=hit.chunk_id,
            document_id=hit.document_id,
            title=hit.title,
            file_name=hit.file_name,
            heading_path=hit.heading_path,
            page_start=hit.page_start,
            page_end=hit.page_end,
            content=hit.content,
        )
        for i, hit in enumerate(result.hits)
    ]
    degraded = list(state.get("degraded", [])) + result.degraded
    writer(
        {
            "type": "retrieval",
            "round": retrieval_round,
            "hits": [
                {
                    "index": hit["index"],
                    "chunk_id": hit["chunk_id"],
                    "document_id": hit["document_id"],
                    "title": hit["title"],
                    "file_name": hit["file_name"],
                    "heading_path": hit["heading_path"],
                    "page_start": hit["page_start"],
                    "page_end": hit["page_end"],
                }
                for hit in candidates
            ],
            "degraded": result.degraded,
        }
    )
    return {
        "candidates": candidates,
        "retrieval_round": retrieval_round,
        "degraded": degraded,
    }


async def grade(state: GraphState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    writer = get_stream_writer()
    writer({"type": "status", "stage": "grade", "round": state.get("retrieval_round", 1)})
    candidates = state.get("candidates", [])
    if not candidates:
        outcome: GradeOutcome = {
            "sufficient": False,
            "relevant_indexes": [],
            "reason": "没有检索到候选资料",
        }
        fallback = False
    else:
        outcome, fallback = await _services(runtime).llm.grade(
            question=state.get("standalone_question", state["question"]),
            candidates=candidates,
        )
    if fallback:
        degraded = list(state.get("degraded", []))
        if "grade_fallback" not in degraded:
            degraded.append("grade_fallback")
        state_updates: dict[str, Any] = {"grade": outcome, "degraded": degraded}
    else:
        state_updates = {"grade": outcome}
    writer(
        {
            "type": "grade",
            "round": state.get("retrieval_round", 1),
            "sufficient": outcome["sufficient"],
            "reason": outcome["reason"],
        }
    )
    # 判为切题时只保留切题的分块进入生成；消融实验 B 可整体关闭裁剪
    if (
        outcome["sufficient"]
        and outcome["relevant_indexes"]
        and _settings(runtime).agent.grade_pruning_enabled
    ):
        keep = set(outcome["relevant_indexes"])
        pruned = [hit for hit in candidates if hit["index"] in keep]
        if pruned:
            state_updates["candidates"] = pruned
    return state_updates


async def rewrite(state: GraphState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    writer = get_stream_writer()
    writer({"type": "status", "stage": "rewrite", "round": state.get("retrieval_round", 1)})
    grade_outcome: dict[str, Any] = dict(state.get("grade") or {})
    queries, fallback = await _services(runtime).llm.rewrite_queries(
        question=state["question"],
        used_queries=state.get("search_queries", []),
        reason=str(grade_outcome.get("reason", "")),
    )
    if fallback:
        # 兜底：用原问题再检索一次
        queries = [state["question"]]
    writer({"type": "rewrite", "round": state.get("retrieval_round", 1), "queries": queries})
    updates: dict[str, Any] = {"search_queries": queries}
    if fallback:
        updates["fallbacks"] = [*state.get("fallbacks", []), "rewrite"]
    return updates


async def generate(state: GraphState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    writer = get_stream_writer()
    writer({"type": "status", "stage": "generate"})
    services = _services(runtime)
    settings = services.settings
    history = history_window(
        list(state.get("messages", []))[:-1], settings.agent.history_max_messages
    )
    context_block = build_context_block(
        state.get("candidates", []), settings.agent.max_context_chars
    )
    answer_parts: list[str] = []
    prompt_tokens = 0
    completion_tokens = 0
    stream = services.llm.stream_answer(
        system=load_prompt("generate"),
        history=history,
        question=state["question"],
        context_block=context_block,
    )
    async for chunk in stream:
        if chunk.usage:
            prompt_tokens = chunk.usage.get("prompt_tokens", prompt_tokens)
            completion_tokens = chunk.usage.get("completion_tokens", completion_tokens)
        answer_parts.append(chunk.content)
        writer({"type": "token", "text": chunk.content})

    raw_answer = "".join(answer_parts)
    cleaned, citations = extract_citations(raw_answer, state.get("candidates", []))
    from langchain_core.messages import AIMessage

    return {
        "answer": cleaned,
        "messages": [AIMessage(content=cleaned)],
        "citations": citations,
        "finish_reason": "stop",
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }


async def no_context(state: GraphState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    # 不调用模型：固定文案可控，不会在拒答时编造内容
    writer = get_stream_writer()
    _ = runtime
    writer({"type": "status", "stage": "generate"})
    for piece in _split_copy(_NO_CONTEXT_COPY):
        writer({"type": "token", "text": piece})
    from langchain_core.messages import AIMessage

    return {
        "answer": _NO_CONTEXT_COPY.strip(),
        "messages": [AIMessage(content=_NO_CONTEXT_COPY.strip())],
        "citations": [],
        "finish_reason": "no_context",
    }


async def small_talk(state: GraphState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    writer = get_stream_writer()
    services = _services(runtime)
    settings = services.settings
    writer({"type": "status", "stage": "generate"})
    history = history_window(
        list(state.get("messages", []))[:-1], settings.agent.history_max_messages
    )
    answer_parts: list[str] = []
    prompt_tokens = 0
    completion_tokens = 0
    stream = services.llm.stream_small_talk(
        system=load_prompt("small_talk"),
        history=history,
        question=state["question"],
    )
    async for chunk in stream:
        if chunk.usage:
            prompt_tokens = chunk.usage.get("prompt_tokens", prompt_tokens)
            completion_tokens = chunk.usage.get("completion_tokens", completion_tokens)
        answer_parts.append(chunk.content)
        writer({"type": "token", "text": chunk.content})
    from langchain_core.messages import AIMessage

    answer = "".join(answer_parts)
    return {
        "answer": answer,
        "messages": [AIMessage(content=answer)],
        "citations": [],
        "finish_reason": "stop",
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }


def route_by_intent(state: GraphState) -> str:
    return str(state.get("intent", "kb_qa"))


def route_after_grade(state: GraphState, runtime: Runtime[TurnContext]) -> str:
    grade_outcome: dict[str, Any] = dict(state.get("grade") or {})
    if grade_outcome.get("sufficient") and state.get("candidates"):
        return "generate"
    if state.get("retrieval_round", 0) < _settings(runtime).agent.max_retrieval_rounds:
        return "rewrite"
    return "no_context"


def _split_copy(text: str) -> list[str]:
    """固定文案按短语切开推送，客户端渲染方式与正常回答一致。"""
    import re

    pieces = [p for p in re.split(r"(?<=[。；：])", text.strip()) if p]
    return pieces or [text]


def _parse_space_ids(runtime: Runtime[TurnContext]) -> list[uuid.UUID]:
    """上下文里的空间 id 以字符串存储（可序列化），检索前转回 UUID 对象。"""
    ids: list[uuid.UUID] = []
    for raw in runtime.context.get("space_ids", []):
        try:
            ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    return ids
