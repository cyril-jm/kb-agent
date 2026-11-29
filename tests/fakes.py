"""确定性假实现：不调用真实模型。词（字符）集合重叠越多，向量越接近。"""

import hashlib
import math
from pathlib import Path

from app.ingest.parser import ParsedDocument

# 常见高频字不参与向量构成，避免所有文本都高度相似
_COMMON_CHARS = set("的了是在有和就不人一上大中小个们来说要对好与及或等并为以于由从对向并但而")

# 可注入的停用词级干扰：标点与空白
_IGNORED_CHARS = set(" \n\t\r，。！？；：（）「」『』、,.;:()[]{}\"'`~@#$%^&*-_=+<>/\\|")


class FakeEmbedder:
    """按字符集合生成确定性向量；用于检索与入库的集成测试。"""

    def __init__(self, dim: int = 1024) -> None:
        self.dim = dim
        self.name = "fake-embedder"
        self.calls = 0
        self.embedded_texts: list[str] = []

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        self.embedded_texts.extend(texts)
        return [self._embed(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        self.calls += 1
        self.embedded_texts.append(text)
        return self._embed(text)

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        for char in set(text) - _COMMON_CHARS - _IGNORED_CHARS:
            digest = hashlib.md5(char.encode("utf-8")).hexdigest()
            vector[int(digest, 16) % self.dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def reset_counters(self) -> None:
        self.calls = 0
        self.embedded_texts.clear()


class FakeReranker:
    """按查询与文档的字符重叠度打分。"""

    name = "fake-reranker"

    def __init__(self) -> None:
        self.calls = 0

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        self.calls += 1
        q = set(query) - _COMMON_CHARS - _IGNORED_CHARS
        if not q:
            return [0.0] * len(documents)
        return [len(q & set(doc)) / len(q) for doc in documents]


class NoopReranker:
    """全部给满分：用于只关心召回与权限、不关心排序的测试。"""

    name = "noop"

    def __init__(self) -> None:
        self.calls = 0

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        self.calls += 1
        return [1.0] * len(documents)


class BrokenReranker:
    """模拟重排服务不可用。"""

    name = "broken"

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        raise RuntimeError("rerank service down")


class BrokenEmbedder(FakeEmbedder):
    """模拟查询向量化失败。"""

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("embed service down")

    async def embed_query(self, text: str) -> list[float]:
        raise RuntimeError("embed service down")


class FakeParser:
    """返回预设 Markdown 的假解析器。"""

    def __init__(self, markdown: str, page_count: int = 1) -> None:
        self._markdown = markdown
        self._page_count = page_count
        self.calls = 0

    async def parse(self, path: Path, mime_type: str) -> ParsedDocument:
        self.calls += 1
        _ = (path, mime_type)
        from app.ingest.parser import first_heading, normalize_markdown

        normalized = normalize_markdown(self._markdown)
        return ParsedDocument(
            markdown=normalized,
            title=first_heading(normalized),
            page_count=self._page_count,
        )


class ScriptedFakeLLM:
    """按场景返回确定结果的假 LLM，实现 app.llm.factory.LLMService 协议。

    - answer_chunks：流式生成的正文片段列表；[C1] 之类的引用标记放在片段里
    - delay：每个片段之间的延迟（秒），用于测试取消与并发
    """

    def __init__(
        self,
        *,
        intent: str = "kb_qa",
        sufficient: bool = True,
        reason: str = "资料切题",
        answer_chunks: list[str] | None = None,
        rewrite_queries: list[str] | None = None,
        delay: float = 0.0,
    ) -> None:
        self.intent = intent
        self.sufficient = sufficient
        self.reason = reason
        self.answer_chunks = answer_chunks or ["根据《员工手册》，", "迟到会影响当月绩效[C1]。"]
        self.rewrite_results = rewrite_queries or []
        self.delay = delay
        self.analyze_calls = 0
        self.grade_calls = 0
        self.received_history_lengths: list[int] = []

    async def analyze(self, question: str, history: list[object]) -> "QueryAnalysis":  # noqa: F821
        from app.llm.factory import QueryAnalysis

        self.analyze_calls += 1
        self.received_history_lengths.append(len(history))
        _ = question
        return QueryAnalysis(
            intent=self.intent,
            standalone_question=question,
            search_queries=[question[:20] or "关键词"],
        )

    async def grade(self, question: str, candidates: list) -> "tuple[GradeOutcome, bool]":  # noqa: F821
        from app.graph.state import GradeOutcome

        self.grade_calls += 1
        _ = question
        outcome: GradeOutcome = {
            "sufficient": self.sufficient,
            "relevant_indexes": [hit["index"] for hit in candidates] if self.sufficient else [],
            "reason": self.reason,
        }
        return outcome, False

    async def rewrite_queries(
        self, question: str, used_queries: list[str], reason: str
    ) -> "tuple[list[str], bool]":
        _ = (used_queries, reason)
        return (self.rewrite_results or [question]), False

    def stream_answer(self, system: str, history: list[object], question: str, context_block: str):
        _ = (system, history, question, context_block)
        return self._stream()

    def stream_small_talk(self, system: str, history: list[object], question: str):
        _ = (system, history, question)
        return self._stream()

    async def _stream(self):
        import asyncio

        from app.llm.factory import StreamChunk

        for piece in self.answer_chunks:
            if self.delay:
                await asyncio.sleep(self.delay)
            yield StreamChunk(content=piece)
