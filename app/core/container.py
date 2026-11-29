"""服务装配：数据库会话、检索器、LLM、检查点与问答图。"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.session import create_engine, create_session_factory
from app.graph.builder import build_graph
from app.llm.factory import LLMService, build_llm
from app.rag.embedder import Embedder, OpenAICompatibleEmbedder
from app.rag.reranker import Reranker
from app.rag.retriever import HybridRetriever


@dataclass
class Services:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    retriever: HybridRetriever
    llm: LLMService
    checkpointer: Any = None
    graph: Any = None


def build_services(
    settings: Settings,
    *,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    llm: LLMService | None = None,
    engine: AsyncEngine | None = None,
) -> Services:
    """装配全部服务。测试可以通过参数注入假实现。"""
    app_engine = engine or create_engine(settings)
    session_factory = create_session_factory(app_engine)
    return Services(
        settings=settings,
        engine=app_engine,
        session_factory=session_factory,
        retriever=HybridRetriever(
            session_factory,
            embedder or OpenAICompatibleEmbedder(settings),
            reranker or _build_reranker(settings),
            settings,
        ),
        llm=llm or build_llm(settings),
    )


def _build_reranker(settings: Settings) -> Reranker:
    from app.rag.reranker import HttpReranker, OrderPreservingReranker

    if settings.rerank.provider == "none" or not settings.rerank.api_key:
        return OrderPreservingReranker()
    return HttpReranker(settings)


def attach_graph(services: Services, checkpointer: Any) -> Any:
    """检查点就绪后构建图；服务对象上保留引用供接口层使用。"""
    services.checkpointer = checkpointer
    services.graph = build_graph(services, checkpointer)
    return services.graph


def thread_config(
    services: Services, session_id: uuid.UUID, callbacks: list[Any]
) -> dict[str, Any]:
    """会话即线程：chat_sessions.id 就是 LangGraph 的 thread_id。"""
    return {
        "configurable": {"thread_id": str(session_id)},
        "recursion_limit": services.settings.agent.recursion_limit,
        "callbacks": callbacks,
    }
