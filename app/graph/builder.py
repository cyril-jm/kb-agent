"""问答图的构建。build_graph 是唯一的构造入口：线上接口与评测脚本共用。"""

from typing import Any, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.graph import nodes
from app.graph.state import GraphState, TurnContext

GraphRef = CompiledStateGraph[Any, Any, Any, Any]


def build_graph(services: object, checkpointer: object = None) -> GraphRef:
    builder = StateGraph(GraphState, context_schema=TurnContext)
    builder.add_node("analyze_query", nodes.analyze_query)
    builder.add_node("retrieve", nodes.retrieve)
    builder.add_node("grade", nodes.grade)
    builder.add_node("rewrite", nodes.rewrite)
    builder.add_node("generate", nodes.generate)
    builder.add_node("no_context", nodes.no_context)
    builder.add_node("small_talk", nodes.small_talk)

    builder.add_edge(START, "analyze_query")
    builder.add_conditional_edges(
        "analyze_query",
        nodes.route_by_intent,
        {"kb_qa": "retrieve", "chitchat": "small_talk"},
    )
    builder.add_edge("retrieve", "grade")
    builder.add_conditional_edges(
        "grade",
        nodes.route_after_grade,
        {"generate": "generate", "rewrite": "rewrite", "no_context": "no_context"},
    )
    builder.add_edge("rewrite", "retrieve")
    for terminal in ("generate", "no_context", "small_talk"):
        builder.add_edge(terminal, END)
    return cast(GraphRef, builder.compile(checkpointer=checkpointer))  # type: ignore[arg-type]
