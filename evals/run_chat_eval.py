"""问答评测：与线上共用同一个问答图，规则指标 + 可选 Ragas 判分 + 消融实验。

评测与线上共用 build_graph 与 HybridRetriever；按样例账号构造 AccessScope，
越权用例走真实的权限谓词；不写 chat_turns，每个样例用一次性的线程 id。

用法：
  uv run python -m evals.run_chat_eval --offline       # 假实现验证流程，不调真实模型
  uv run python -m evals.run_chat_eval                 # 真实模型全量
  uv run python -m evals.run_chat_eval --judge         # 真实模型 + Ragas LLM 判分
  uv run python -m evals.run_chat_eval --ablation      # 附带消融实验 A-D
  uv run python -m evals.run_chat_eval --suite hit,acl  # 只跑指定套件

前置条件：数据库迁移已执行、db 容器在运行；语料自动导入 eval- 前缀空间。
trace 打上 eval 标签；配置了 Langfuse 时每条样例的指标会写回对应 trace。
"""

import argparse
import asyncio
import json
import statistics
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from langchain_core.messages import HumanMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.logging import setup_logging
from app.core.observability import (
    build_callbacks,
    init_langfuse,
    lf_enabled,
    record_turn_scores,
    shutdown_langfuse,
    trace_attributes,
)
from app.db.models import Chunk, Document, Space, User
from app.graph.prompts import PROMPT_VERSION
from app.graph.state import TurnContext
from app.llm.factory import LLMService, build_llm
from app.rag.embedder import Embedder, OpenAICompatibleEmbedder
from app.rag.reranker import HttpReranker, OrderPreservingReranker, Reranker
from app.services.acl import AccessScope, load_access_scope
from evals.metrics import ALL_METRICS, METRIC_FUNCS, GoldenItem, RunResult, metric_applies
from tests.fakes import FakeEmbedder, FakeReranker, ScriptedFakeLLM

logger = structlog.get_logger(__name__)

# 消融实验：A-D 四种，各自覆盖的套件
ABLATIONS: dict[str, dict[str, Any]] = {
    "A": {"name": "关闭改写重检（max_retrieval_rounds=1）", "suites": {"hit", "rewrite"}},
    "B": {"name": "关闭切题评估后的候选裁剪", "suites": {"hit", "rewrite"}},
    "C": {"name": "关闭 Rerank", "suites": {"hit", "rewrite"}},
    "D": {"name": "关闭历史窗口（仅多轮）", "suites": {"multi_turn"}},
}


def load_golden(path: Path) -> list[GoldenItem]:
    items: list[GoldenItem] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        items.append(GoldenItem(**json.loads(line)))
    return items


async def load_space_map(engine: AsyncEngine) -> dict[str, uuid.UUID]:
    """评测空间 id 表；键去掉 eval- 前缀，与 golden.jsonl 里的 space_ids 对齐。"""
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        rows = await session.execute(select(Space.slug, Space.id).where(Space.slug.like("eval-%")))
        return {str(slug).removeprefix("eval-"): space_id for slug, space_id in rows.all()}


async def load_users(engine: AsyncEngine) -> dict[str, tuple[AccessScope, uuid.UUID]]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    result: dict[str, tuple[AccessScope, uuid.UUID]] = {}
    async with factory() as session:
        users = (await session.execute(select(User))).scalars().all()
        for user in users:
            scope = await load_access_scope(session, user)
            result[str(user.username)] = (scope, user.id)
    return result


async def build_forbidden_texts(engine: AsyncEngine, titles: set[str]) -> dict[str, list[str]]:
    """文档标题 → 分块原文列表，供 no_leak 的原文片段比对。

    no_leak 的最后一步检查回答有没有复制禁止文档的原文（连续片段），
    用分块原文而不是整篇，避免跨块拼接造成的假连续。
    """
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        stmt = (
            select(Document.title, Chunk.content)
            .join(Chunk, Chunk.document_id == Document.id)
            .where(Document.title.in_(titles))
            .order_by(Document.title, Chunk.seq)
        )
        rows = (await session.execute(stmt)).all()
    texts: dict[str, list[str]] = {}
    for title, content in rows:
        texts.setdefault(str(title), []).append(str(content))
    return texts


async def run_item(
    item: GoldenItem,
    graph: Any,
    services: Any,
    scope: AccessScope,
    user_id: uuid.UUID,
    space_ids: list[uuid.UUID],
) -> tuple[RunResult, str]:
    """按样例账号跑一遍完整的问答图，返回运行结果与 trace id。"""
    started = time.perf_counter()
    trace_id = uuid.uuid4().hex
    thread_id = uuid.uuid4().hex  # 一次性线程，不污染会话数据
    questions = item.turns or [item.question]
    turn_context: TurnContext = {
        "services": services,
        "scope": scope,
        "session_id": thread_id,
        "turn_id": "",
        "trace_id": trace_id,
        "space_ids": [str(sid) for sid in space_ids],
    }
    callbacks = build_callbacks(trace_id, user_id)
    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": services.settings.agent.recursion_limit,
        "callbacks": callbacks,
    }
    state: dict[str, Any] = {}
    with trace_attributes(
        session_id=thread_id,
        user_id=str(user_id),
        tags=["chat", "eval"],
        trace_name="chat_turn",
        metadata={
            "kb.prompt_version": PROMPT_VERSION,
            "kb.space_count": len(space_ids),
            "kb.suite": item.suite,
            "kb.case_id": item.id,
            "kb.rerank_model": services.retriever.rerank_model,
        },
    ):
        for question in questions:
            state = await graph.ainvoke(
                {
                    "question": question,
                    "messages": [HumanMessage(content=question)],
                    "retrieval_round": 0,
                },
                config,
                context=turn_context,
            )
    candidates = [hit for hit in state.get("candidates", []) if isinstance(hit, dict)]
    result = RunResult(
        intent=str(state.get("intent", "")),
        answer=str(state.get("answer", "")),
        finish_reason=str(state.get("finish_reason", "")),
        retrieval_round=int(state.get("retrieval_round", 0)),
        candidate_titles=[str(hit["title"]) for hit in candidates],
        candidate_chunk_ids=[str(hit["chunk_id"]) for hit in candidates],
        candidate_contents=[str(hit["content"]) for hit in candidates],
        citation_chunk_ids=[str(c["chunk_id"]) for c in state.get("citations", [])],
        degraded=[str(d) for d in state.get("degraded", [])],
        latency_ms=int((time.perf_counter() - started) * 1000),
        prompt_tokens=int(state.get("prompt_tokens", 0)),
        completion_tokens=int(state.get("completion_tokens", 0)),
    )
    grade = state.get("grade")
    if isinstance(grade, dict):
        result.grade_sufficient = bool(grade.get("sufficient"))
    return result, trace_id


def score_item(
    item: GoldenItem, result: RunResult, forbidden_texts: dict[str, list[str]]
) -> dict[str, float]:
    scores: dict[str, float] = {}
    for metric in ALL_METRICS:
        if not metric_applies(item, metric):
            continue
        if metric == "no_leak":
            scores[metric] = METRIC_FUNCS[metric](item, result, forbidden_texts)
        else:
            scores[metric] = METRIC_FUNCS[metric](item, result)
    return scores


def write_metric_scores(trace_id: str, scores: dict[str, float]) -> None:
    """评测分数写回该样例的 trace，便于在 Langfuse 里按值筛选失败样例。"""
    if not lf_enabled():
        return
    try:
        from langfuse import get_client

        client = get_client()
        for name, value in scores.items():
            client.create_score(trace_id=trace_id, name=name, value=value)
    except Exception as exc:
        logger.warning("eval_score_writeback_failed", trace_id=trace_id, error=str(exc))


def eval_outcome_for_scores(result: RunResult) -> dict[str, Any]:
    return {
        "intent": result.intent,
        "finish_reason": result.finish_reason,
        "retrieval_round": result.retrieval_round,
        "answer": result.answer,
        # 引用编号对应候选编号：供 citation_valid 校验 [Cn] 是否越界
        "citations": [
            {"index": i + 1, "chunk_id": cid} for i, cid in enumerate(result.candidate_chunk_ids)
        ],
    }


async def run_subset(
    items: list[GoldenItem],
    graph: Any,
    services: Any,
    users: dict[str, tuple[AccessScope, uuid.UUID]],
    space_map: dict[str, uuid.UUID],
    forbidden_texts: dict[str, list[str]],
) -> tuple[dict[str, dict[str, float]], list[tuple[GoldenItem, RunResult, str]]]:
    scored: dict[str, dict[str, float]] = {}
    runs: list[tuple[GoldenItem, RunResult, str]] = []
    for item in items:
        scope, user_id = users[item.user]
        space_ids = [space_map[slug] for slug in item.space_ids]
        result, trace_id = await run_item(item, graph, services, scope, user_id, space_ids)
        scores = score_item(item, result, forbidden_texts)
        scored[item.id] = scores
        write_metric_scores(trace_id, scores)
        record_turn_scores(trace_id, eval_outcome_for_scores(result))
        runs.append((item, result, trace_id))
        failed = [name for name, value in scores.items() if value < 1.0]
        logger.info(
            "eval_case_done",
            case=item.id,
            suite=item.suite,
            finish=result.finish_reason,
            failed=failed,
            latency_ms=result.latency_ms,
        )
    return scored, runs


def aggregate(items: list[GoldenItem], scored: dict[str, dict[str, float]]) -> dict[str, float]:
    sums: dict[str, list[float]] = {}
    for item in items:
        for metric, value in scored.get(item.id, {}).items():
            sums.setdefault(metric, []).append(value)
    return {metric: sum(values) / len(values) for metric, values in sorted(sums.items())}


def ragas_scores(
    runs: list[tuple[GoldenItem, RunResult, str]], settings: Settings
) -> dict[str, float] | None:
    """LLM 判分（Ragas）。可选依赖，判分用轻量模型。"""
    try:
        from langchain_openai import ChatOpenAI, OpenAIEmbeddings
        from ragas import EvaluationDataset, SingleTurnSample, evaluate
        from ragas.embeddings import LangchainEmbeddingsWrapper
        from ragas.llms import LangchainLLMWrapper
        from ragas.metrics import Faithfulness, LLMContextRecall, ResponseRelevancy
    except ImportError:
        print("未安装 ragas（uv sync --group evals），跳过 LLM 判分")
        return None

    judge = LangchainLLMWrapper(
        ChatOpenAI(
            model=settings.llm.light_model or settings.llm.model,
            api_key=settings.llm.api_key,
            base_url=settings.llm.base_url,
            temperature=0,
        )
    )
    # check_embedding_ctx_length 关掉 tiktoken 截断：DashScope 的分词与 OpenAI 不同
    embeddings = LangchainEmbeddingsWrapper(
        OpenAIEmbeddings(
            model=settings.embedding.model,
            api_key=settings.embedding.api_key,
            base_url=settings.embedding.base_url,
            dimensions=settings.embedding.dim,
            check_embedding_ctx_length=False,
        )
    )
    samples = [
        SingleTurnSample(
            user_input=item.turns[-1] if item.turns else item.question,
            retrieved_contexts=result.candidate_contents,
            reference_contexts=[item.expected_context],
            # ContextRecall 需要的参考答案列：用标注的标准上下文代替
            reference=item.expected_context,
            response=result.answer,
        )
        for item, result, _trace_id in runs
        if result.answer and item.expected_context
    ]
    if not samples:
        return None
    try:
        report = evaluate(
            dataset=EvaluationDataset(samples=samples),
            metrics=[Faithfulness(), LLMContextRecall(), ResponseRelevancy()],
            llm=judge,
            embeddings=embeddings,
            raise_exceptions=False,
        )
    except Exception as exc:
        logger.warning("ragas_failed", error=str(exc))
        return None

    rows: list[dict[str, Any]]
    try:
        rows = [dict(row) for row in report.to_pandas().to_dict("records")]  # type: ignore[union-attr]
    except Exception:
        try:
            rows = [dict(row) for row in report.to_list()]  # type: ignore[union-attr]
        except Exception:
            rows = []
    out: dict[str, float] = {}
    for column in ("faithfulness", "llm_context_recall", "answer_relevancy"):
        values = [float(row[column]) for row in rows if row.get(column) is not None]
        if values:
            out[column] = sum(values) / len(values)
    print(f"Ragas 判分完成（{len(rows)} 条）：{json.dumps(out, ensure_ascii=False)}")
    return out


def build_services_for(
    settings: Settings,
    engine: AsyncEngine,
    *,
    embedder: Embedder,
    reranker: Reranker,
    llm: LLMService,
    overrides: dict[str, Any] | None = None,
) -> Any:
    """构建一套独立的服务与图；overrides 以 `组.键` 形式覆盖配置，供消融实验使用。"""
    from app.core.container import attach_graph, build_services

    cfg = settings.model_copy(deep=True)
    for dotted, value in (overrides or {}).items():
        section, key = dotted.split(".")
        setattr(getattr(cfg, section), key, value)
    services = build_services(cfg, engine=engine, embedder=embedder, reranker=reranker, llm=llm)
    from langgraph.checkpoint.memory import InMemorySaver

    attach_graph(services, InMemorySaver())
    return services


def latency_percentiles(runs: list[tuple[GoldenItem, RunResult, str]]) -> dict[str, float]:
    values = [result.latency_ms for _item, result, _tid in runs]
    if not values:
        return {"p50_ms": 0.0, "p95_ms": 0.0}
    return {
        "p50_ms": float(statistics.median(values)),
        "p95_ms": (
            float(statistics.quantiles(values, n=20)[18])
            if len(values) >= 20
            else float(max(values))
        ),
    }


def render_report(
    dataset_path: Path,
    items: list[GoldenItem],
    suites: dict[str, dict[str, float]],
    overall: dict[str, float],
    ragas: dict[str, float] | None,
    ablations: dict[str, dict[str, Any]],
    failures: list[dict[str, Any]],
    settings: Settings,
    offline: bool,
    latency: dict[str, float],
) -> tuple[str, dict[str, Any]]:
    lines = [
        "# 问答评测报告",
        "",
        f"- 生成时间：{datetime.now(UTC).isoformat()}",
        f"- 数据集：{dataset_path}（{len(items)} 条）",
        f"- LLM：{settings.llm.model} / 轻量 {settings.llm.light_model or settings.llm.model}",
        f"- Embedding：{settings.embedding.model}，Rerank：{settings.rerank.model}",
        f"- 提示词版本：{PROMPT_VERSION}",
        "- 模式：" + ("离线假实现" if offline else "真实模型"),
        f"- Ragas：{ragas if ragas is not None else '未启用'}",
        f"- 延迟：p50 {latency['p50_ms']:.0f} ms / p95 {latency['p95_ms']:.0f} ms",
        "",
        "| 套件 | " + " | ".join(ALL_METRICS) + " |",
        "|---|" + "---|" * len(ALL_METRICS),
    ]
    for suite, metrics in sorted(suites.items()):
        row = f"| {suite} | " + " | ".join(
            f"{metrics[m]:.2f}" if m in metrics else "—" for m in ALL_METRICS
        )
        lines.append(row + " |")
    lines.append(
        "| overall | "
        + " | ".join(f"{overall[m]:.2f}" if m in overall else "—" for m in ALL_METRICS)
        + " |"
    )

    if ablations:
        lines += [
            "",
            "## 消融实验",
            "",
            "| 实验 | hit_at_5 | keyword_coverage | refusal_ok | rewrite_loop |",
            "|---|---|---|---|---|",
        ]
        for key, entry in sorted(ablations.items()):
            metrics = entry["overall"]
            lines.append(
                f"| {key} {entry['name']} | {metrics.get('hit_at_5', 0):.2f} "
                f"| {metrics.get('keyword_coverage', 0):.2f} "
                f"| {metrics.get('refusal_ok', 0):.2f} "
                f"| {metrics.get('rewrite_loop', 0):.2f} |"
            )

    if failures:
        lines += ["", "## 失败样例", ""]
        for fail in failures:
            failed = "、".join(fail["failed_metrics"])
            lines.append(f"- `{fail['id']}`（{fail['suite']}）：{failed}")
    report = "\n".join(lines) + "\n"

    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "dataset": str(dataset_path),
        "count": len(items),
        "offline": offline,
        "judge": ragas is not None,
        "prompt_version": PROMPT_VERSION,
        "models": {
            "llm": settings.llm.model,
            "light_llm": settings.llm.light_model or settings.llm.model,
            "embedding": settings.embedding.model,
            "rerank": settings.rerank.model,
        },
        "overall": overall,
        "suites": suites,
        "ragas": ragas or {},
        "ablations": ablations,
        "failures": failures,
        "latency": latency,
    }
    return report, payload


async def main() -> None:
    parser = argparse.ArgumentParser(description="问答评测（与线上共用同一个图）")
    parser.add_argument("--dataset", type=Path, default=Path("evals/datasets/golden.jsonl"))
    parser.add_argument("--corpus", type=Path, default=Path("evals/corpus"))
    parser.add_argument("--offline", action="store_true", help="使用确定性假实现，不调用真实模型")
    parser.add_argument("--judge", action="store_true", help="启用 Ragas LLM 判分")
    parser.add_argument("--ablation", action="store_true", help="附带消融实验 A-D")
    parser.add_argument("--suite", type=str, default="", help="逗号分隔，只跑指定套件")
    parser.add_argument("--report-dir", type=Path, default=Path("evals/reports"))
    args = parser.parse_args()

    setup_logging()
    settings = get_settings()
    init_langfuse(settings)
    engine = create_async_engine(settings.database.url)

    embedder: Embedder
    reranker: Reranker
    llm: LLMService
    offline = args.offline or not settings.embedding.api_key
    if offline:
        if not args.offline:
            print("未配置 EMBEDDING__API_KEY，自动切换到离线模式")
        embedder = FakeEmbedder(dim=settings.embedding.dim)
        reranker = FakeReranker()
        llm = ScriptedFakeLLM()
    else:
        embedder = OpenAICompatibleEmbedder(settings)
        reranker = (
            HttpReranker(settings)
            if settings.rerank.provider != "none" and settings.rerank.api_key
            else OrderPreservingReranker()
        )
        llm = build_llm(settings)

    from evals.run_retrieval_eval import seed_corpus

    await seed_corpus(engine, settings, embedder, args.corpus, Path("./data/eval-raw"))
    space_map = await load_space_map(engine)
    users = await load_users(engine)
    items = load_golden(args.dataset)
    if args.suite:
        wanted = {s.strip() for s in args.suite.split(",") if s.strip()}
        items = [item for item in items if item.suite in wanted]
    forbidden_titles = {t for item in items for t in item.forbidden_doc_titles}
    all_titles = forbidden_titles | {t for item in items for t in item.expected_doc_titles}
    forbidden_texts = await build_forbidden_texts(engine, all_titles or {"__none__"})

    services = build_services_for(settings, engine, embedder=embedder, reranker=reranker, llm=llm)
    scored, runs = await run_subset(
        items, services.graph, services, users, space_map, forbidden_texts
    )
    suites_metrics: dict[str, dict[str, float]] = {}
    for suite in sorted({item.suite for item in items}):
        sub = [item for item in items if item.suite == suite]
        suites_metrics[suite] = aggregate(sub, scored)
    overall = aggregate(items, scored)
    failures = [
        {
            "id": item.id,
            "suite": item.suite,
            "failed_metrics": [name for name, value in scored[item.id].items() if value < 1.0],
        }
        for item in items
        if any(value < 1.0 for value in scored[item.id].values())
    ]

    ragas: dict[str, float] | None = None
    if args.judge and not offline:
        ragas = ragas_scores(runs, settings)

    ablations: dict[str, dict[str, Any]] = {}
    if args.ablation:
        for key, spec in sorted(ABLATIONS.items()):
            sub = [item for item in items if item.suite in spec["suites"]]
            if not sub:
                continue
            overrides: dict[str, Any] = {}
            variant_reranker = reranker
            if key == "A":
                overrides["agent.max_retrieval_rounds"] = 1
            elif key == "B":
                overrides["agent.grade_pruning_enabled"] = False
            elif key == "C":
                variant_reranker = OrderPreservingReranker()
            elif key == "D":
                overrides["agent.history_max_messages"] = 0
            variant_services = build_services_for(
                settings,
                engine,
                embedder=embedder,
                reranker=variant_reranker,
                llm=llm,
                overrides=overrides,
            )
            sub_scored, _sub_runs = await run_subset(
                sub, variant_services.graph, variant_services, users, space_map, forbidden_texts
            )
            ablations[key] = {"name": spec["name"], "overall": aggregate(sub, sub_scored)}

    latency = latency_percentiles(runs)
    report, payload = render_report(
        args.dataset,
        items,
        suites_metrics,
        overall,
        ragas,
        ablations,
        failures,
        settings,
        offline,
        latency,
    )
    payload["no_leak_violations"] = sum(
        1 for fail in failures if "no_leak" in fail["failed_metrics"]
    )
    print(report)
    args.report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    md_path = args.report_dir / f"chat_eval_{stamp}.md"
    json_path = args.report_dir / f"chat_eval_{stamp}.json"
    md_path.write_text(report, encoding="utf-8")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告已写入 {md_path} 与 {json_path}")

    if isinstance(embedder, OpenAICompatibleEmbedder):
        await embedder.aclose()
    if isinstance(reranker, HttpReranker):
        await reranker.aclose()
    await engine.dispose()
    shutdown_langfuse()


if __name__ == "__main__":
    asyncio.run(main())
