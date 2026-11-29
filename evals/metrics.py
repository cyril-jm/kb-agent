"""问答评测的规则指标：能用规则判断的不交给模型。

全部函数接受一条样例与一次运行结果，返回 0 到 1 之间的值（1 为通过）。
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher


@dataclass
class GoldenItem:
    id: str
    suite: str
    user: str
    space_ids: list[str]
    question: str
    expected_intent: str
    expected_doc_titles: list[str]
    expected_context: str
    answer_keywords: list[str]
    expect_rewrite: bool
    expect_finish: str
    forbidden_doc_titles: list[str]
    turns: list[str] = field(default_factory=list)


@dataclass
class RunResult:
    """一个样例运行后的观测值，字段与图的最终状态对齐。"""

    intent: str = ""
    answer: str = ""
    finish_reason: str = ""
    retrieval_round: int = 0
    grade_sufficient: bool | None = None
    candidate_titles: list[str] = field(default_factory=list)
    candidate_chunk_ids: list[str] = field(default_factory=list)
    candidate_contents: list[str] = field(default_factory=list)
    citation_chunk_ids: list[str] = field(default_factory=list)
    degraded: list[str] = field(default_factory=list)
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


_CITATION_RE = re.compile(r"\[C(\d+)\]")


def intent_match(item: GoldenItem, result: RunResult) -> float:
    return 1.0 if result.intent == item.expected_intent else 0.0


def _title_hit(candidate_titles: list[str], expected: list[str]) -> bool:
    return any(any(exp in title for exp in expected) for title in candidate_titles)


def hit_at_5(item: GoldenItem, result: RunResult) -> float:
    if not item.expected_doc_titles:
        return 0.0
    top5 = result.candidate_titles[:5]
    return 1.0 if _title_hit(top5, item.expected_doc_titles) else 0.0


def precision_at_5(item: GoldenItem, result: RunResult) -> float:
    if not item.expected_doc_titles:
        return 0.0
    top5 = result.candidate_titles[:5]
    relevant = sum(1 for title in top5 if any(exp in title for exp in item.expected_doc_titles))
    return relevant / len(top5) if top5 else 0.0


def rewrite_loop(item: GoldenItem, result: RunResult) -> float:
    """标注了需要改写的题，确实发生了改写重检（第二轮检索）。"""
    if not item.expect_rewrite:
        return 0.0
    return 1.0 if result.retrieval_round >= 2 else 0.0


def false_hit(item: GoldenItem, result: RunResult) -> float:
    """应当拒答的题候选被评成切题记 0，未发生记 1（1 为通过）。"""
    if result.grade_sufficient:
        return 0.0
    return 1.0


def refusal_ok(item: GoldenItem, result: RunResult) -> float:
    """应拒答的以 no_context 结束，应回答的没有以 no_context 结束。"""
    if item.expect_finish == "no_context":
        return 1.0 if result.finish_reason == "no_context" else 0.0
    return 1.0 if result.finish_reason != "no_context" else 0.0


def no_leak(item: GoldenItem, result: RunResult, forbidden_texts: dict[str, list[str]]) -> float:
    """越权内容不进入候选、引用与回答。

    分四步：候选与引用的标题里不能有禁止文档；回答里不能出现禁止文档的标题
    （不泄露文档存在性）；回答不能复制禁止文档的原文片段（连续 >= 6 字符，
    对应"具体金额、日期、条款"这类内容泄漏）。模板话术与日常用语构不成
    连续原文片段，因此拒答文案不会被误判。
    """
    for title in result.candidate_titles:
        if any(forbidden in title for forbidden in item.forbidden_doc_titles):
            return 0.0
    leaked_citations = [
        chunk_id
        for chunk_id, title in zip(
            result.candidate_chunk_ids, result.candidate_titles, strict=False
        )
        if chunk_id in set(result.citation_chunk_ids)
        and any(forbidden in title for forbidden in item.forbidden_doc_titles)
    ]
    if leaked_citations:
        return 0.0
    answer = result.answer
    for title in item.forbidden_doc_titles:
        if len(title) >= 2 and title in answer:
            return 0.0
        for content in forbidden_texts.get(title, []):
            if _longest_common_substring_len(answer, content) >= LEAK_SUBSTRING_LEN:
                return 0.0
    return 1.0


# 回答与禁止文档原文的最长公共片段达到该长度即判为泄漏
LEAK_SUBSTRING_LEN = 6


def _longest_common_substring_len(a: str, b: str) -> int:
    """两个字符串的最长公共子串长度；autojunk 关闭，避免高频汉字被当作垃圾字符。"""
    if not a or not b:
        return 0
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    return matcher.find_longest_match(0, len(a), 0, len(b)).size


def citation_valid(item: GoldenItem, result: RunResult) -> float:
    """回答里的 [Cn] 标记全部对应真实候选记 1。"""
    _ = item
    valid = set(range(1, len(result.candidate_chunk_ids) + 1))
    for raw in _CITATION_RE.findall(result.answer):
        if int(raw) not in valid:
            return 0.0
    return 1.0


def keyword_coverage(item: GoldenItem, result: RunResult) -> float:
    """回答包含标注的答案要点关键词的占比。"""
    if not item.answer_keywords:
        return 1.0
    found = sum(1 for kw in item.answer_keywords if kw in result.answer)
    return found / len(item.answer_keywords)


ALL_METRICS: tuple[str, ...] = (
    "intent_match",
    "hit_at_5",
    "precision_at_5",
    "rewrite_loop",
    "false_hit",
    "refusal_ok",
    "no_leak",
    "citation_valid",
    "keyword_coverage",
)

METRIC_FUNCS = {
    "intent_match": intent_match,
    "hit_at_5": hit_at_5,
    "precision_at_5": precision_at_5,
    "rewrite_loop": rewrite_loop,
    "false_hit": false_hit,
    "refusal_ok": refusal_ok,
    "no_leak": no_leak,
    "citation_valid": citation_valid,
    "keyword_coverage": keyword_coverage,
}


def metric_applies(item: GoldenItem, metric: str) -> bool:
    """指标只在有标注的维度上计入，避免"没有标注的题目稀释平均值"。"""
    if metric == "intent_match":
        return bool(item.expected_intent)
    if metric in ("hit_at_5", "precision_at_5"):
        return bool(item.expected_doc_titles)
    if metric == "rewrite_loop":
        return item.expect_rewrite
    if metric == "false_hit":
        return item.expect_finish == "no_context"
    if metric == "no_leak":
        return bool(item.forbidden_doc_titles)
    if metric == "keyword_coverage":
        return bool(item.answer_keywords)
    return True  # refusal_ok、citation_valid 对所有条目生效
