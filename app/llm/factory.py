"""LLM 客户端的接口契约与装配。

接口刻意收窄为问答图需要的四个动作；测试里用脚本化的假实现替换，
评测与线上共用同一个真实实现。
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol, cast

import structlog
from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from app.core.config import Settings
from app.graph.state import GradeOutcome, SearchHit

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class StreamChunk:
    content: str
    usage: dict[str, int] | None = None


class QueryAnalysis:
    def __init__(
        self,
        intent: str,
        standalone_question: str,
        search_queries: list[str],
        fallback: bool = False,
    ) -> None:
        self.intent = intent
        self.standalone_question = standalone_question
        self.search_queries = search_queries
        # 兜底触发标记，写进 trace 供评测统计
        self.fallback = fallback


class LLMService(Protocol):
    async def analyze(self, question: str, history: list[BaseMessage]) -> QueryAnalysis: ...

    async def grade(
        self, question: str, candidates: list[SearchHit]
    ) -> tuple[GradeOutcome, bool]: ...

    async def rewrite_queries(
        self, question: str, used_queries: list[str], reason: str
    ) -> tuple[list[str], bool]: ...

    def stream_answer(
        self, system: str, history: list[BaseMessage], question: str, context_block: str
    ) -> AsyncIterator[StreamChunk]: ...


class OpenAICompatibleLLM:
    """走 OpenAI 兼容协议（阿里云百炼 DashScope）的实现。"""

    def __init__(self, settings: Settings) -> None:
        from langchain_openai import ChatOpenAI

        common: dict[str, object] = dict(
            api_key=settings.llm.api_key,
            base_url=settings.llm.base_url,
            temperature=settings.llm.temperature,
            streaming=True,
        )
        self._model = ChatOpenAI(model=settings.llm.model, **common)  # type: ignore[arg-type]
        if settings.llm.light_model and settings.llm.light_model != settings.llm.model:
            self._light = ChatOpenAI(model=settings.llm.light_model, **common)  # type: ignore[arg-type]
        else:
            self._light = self._model

    async def analyze(self, question: str, history: list[BaseMessage]) -> QueryAnalysis:
        from langchain_core.messages import HumanMessage, SystemMessage

        from app.graph.prompts import load_prompt
        from app.graph.schemas import QueryAnalysisModel

        messages: list[BaseMessage] = [SystemMessage(content=load_prompt("analyze"))]
        messages.extend(history)
        messages.append(HumanMessage(content=question))
        try:
            structured = self._light.with_structured_output(QueryAnalysisModel)
            result = cast(
                BaseModel,
                await structured.ainvoke(messages),
            )
            data = cast(QueryAnalysisModel, result)
            return QueryAnalysis(
                intent=data.intent,
                standalone_question=data.standalone_question,
                search_queries=data.search_queries[:3],
            )
        except Exception as exc:
            # 兜底：意图按 kb_qa 处理，检索词用原问题
            logger.warning("analyze_fallback", error=str(exc))
            return QueryAnalysis(
                intent="kb_qa",
                standalone_question=question,
                search_queries=[question],
                fallback=True,
            )

    async def grade(self, question: str, candidates: list[SearchHit]) -> tuple[GradeOutcome, bool]:
        from langchain_core.messages import HumanMessage, SystemMessage

        from app.graph.prompts import load_prompt
        from app.graph.schemas import GradeResultModel

        context = "\n\n".join(
            f"[C{hit['index']}] {hit['title']} › {' › '.join(hit['heading_path'])}\n"
            f"{hit['content'][:300]}"
            for hit in candidates
        )
        messages: list[BaseMessage] = [
            SystemMessage(content=load_prompt("grade")),
            HumanMessage(content=f"问题：{question}\n\n候选资料：\n{context}"),
        ]
        try:
            structured = self._light.with_structured_output(GradeResultModel)
            result = cast(
                GradeResultModel,
                await structured.ainvoke(messages),
            )
            outcome: GradeOutcome = {
                "sufficient": result.sufficient,
                "relevant_indexes": result.relevant_indexes,
                "reason": result.reason,
            }
            return outcome, False
        except Exception as exc:
            # 兜底：视为切题，候选全部交给生成节点，由提示词约束"资料不足要说明"
            logger.warning("grade_fallback", error=str(exc))
            return (
                GradeOutcome(
                    sufficient=True,
                    relevant_indexes=[hit["index"] for hit in candidates],
                    reason="评估失败，兜底放行",
                ),
                True,
            )

    async def rewrite_queries(
        self, question: str, used_queries: list[str], reason: str
    ) -> tuple[list[str], bool]:
        from langchain_core.messages import HumanMessage, SystemMessage

        from app.graph.prompts import load_prompt
        from app.graph.schemas import RewriteResultModel

        messages: list[BaseMessage] = [
            SystemMessage(content=load_prompt("rewrite")),
            HumanMessage(
                content=f"原问题：{question}\n已用检索词：{'、'.join(used_queries)}\n"
                f"评估理由：{reason}"
            ),
        ]
        try:
            structured = self._light.with_structured_output(RewriteResultModel)
            result = cast(
                RewriteResultModel,
                await structured.ainvoke(messages),
            )
            return result.queries[:3], False
        except Exception as exc:
            # 兜底：用原问题再检索一次
            logger.warning("rewrite_fallback", error=str(exc))
            return [question], True

    async def _astream(
        self,
        model: Any,
        system: str,
        history: list[BaseMessage],
        user_content: str,
    ) -> AsyncIterator[StreamChunk]:
        from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage

        messages: list[BaseMessage] = [SystemMessage(content=system)]
        messages.extend(history)
        messages.append(HumanMessage(content=user_content))
        usage: dict[str, int] | None = None
        async for chunk in model.astream(messages):
            if isinstance(chunk, AIMessageChunk) and chunk.content:
                if chunk.usage_metadata:
                    usage = {
                        "prompt_tokens": int(chunk.usage_metadata.get("input_tokens", 0)),
                        "completion_tokens": int(chunk.usage_metadata.get("output_tokens", 0)),
                    }
                text = chunk.content if isinstance(chunk.content, str) else str(chunk.content)
                yield StreamChunk(content=text, usage=usage)

    def stream_answer(
        self, system: str, history: list[BaseMessage], question: str, context_block: str
    ) -> AsyncIterator[StreamChunk]:
        user_content = (
            f"问题：{question}\n\n参考资料：\n{context_block}"
            if context_block
            else f"问题：{question}"
        )
        return self._astream(self._model, system, history, user_content)

    def stream_small_talk(
        self, system: str, history: list[BaseMessage], question: str
    ) -> AsyncIterator[StreamChunk]:
        return self._astream(self._model, system, history, question)


def build_llm(settings: Settings) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(settings)
