"""检索离线评测：四种模式（纯向量 / 纯关键词 / 混合 / 混合加重排）、越权检查与耗时。

评测与线上共用同一个 HybridRetriever；不调用 LLM，直接对标注用例跑检索。

用法：
  uv run python -m evals.run_retrieval_eval --offline   # 假实现，无 API key 也能跑
  uv run python -m evals.run_retrieval_eval             # 使用 .env 里的 DashScope 配置

前置条件：数据库已执行迁移，docker compose 的 db 服务在运行。
评测数据使用 eval- 前缀的空间，重复执行时先删除旧的评测空间。
"""

import argparse
import asyncio
import json
import math
import statistics
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.logging import setup_logging
from app.db.models import Chunk, Document, IngestJob, Space, User
from app.db.models.enums import Clearance, DocStatus, JobStatus, Visibility
from app.ingest.parser import TextParser
from app.ingest.pipeline import IngestServices, run_pipeline
from app.rag.embedder import Embedder, OpenAICompatibleEmbedder
from app.rag.reranker import HttpReranker, Reranker
from app.rag.retriever import HybridRetriever, QuerySpec, RetrievalResult
from app.services.acl import AccessScope, load_access_scope
from app.services.demo_seed import seed_demo
from app.services.storage import LocalStorage
from tests.fakes import FakeEmbedder, FakeReranker

logger = structlog.get_logger(__name__)

MODES: list[tuple[str, tuple[str, ...], bool]] = [
    ("vector", ("vector",), False),
    ("keyword", ("keyword",), False),
    ("hybrid", ("vector", "keyword"), False),
    ("hybrid_rerank", ("vector", "keyword"), True),
]


@dataclass(frozen=True)
class Case:
    id: str
    type: str  # hit / deny
    user: str
    query: str
    expect_title: str
    expect_section: str = ""


def load_cases(path: Path) -> list[Case]:
    cases: list[Case] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        cases.append(
            Case(
                id=raw["id"],
                type=raw["type"],
                user=raw["user"],
                query=raw["query"],
                expect_title=raw["expect_title"],
                expect_section=raw.get("expect_section", ""),
            )
        )
    return cases


async def seed_corpus(
    engine: AsyncEngine,
    settings: Settings,
    embedder: Embedder,
    corpus_dir: Path,
    storage_dir: Path,
) -> dict[str, int]:
    """建立评测空间并入库语料，返回 文档标题 → 分块数。"""
    factory = async_sessionmaker(engine, expire_on_commit=False)
    storage = LocalStorage(str(storage_dir))

    async with factory() as session:
        ids = await seed_demo(session, settings)
        await session.commit()
        # 删除旧的评测空间（级联删除其中的文档与分块）
        old_spaces = await session.execute(select(Space.id).where(Space.slug.like("eval-%")))
        old_ids = list(old_spaces.scalars())
        if old_ids:
            await session.execute(delete(Space).where(Space.id.in_(old_ids)))
            await session.commit()

    from app.db.models import SpaceMember
    from app.db.models.enums import SpaceRole

    space_defs = {
        "eval-company-policy": {"name": "评测-公司制度", "is_public": True},
        "eval-rd-docs": {"name": "评测-研发中心文档", "is_public": False},
        "eval-finance-internal": {"name": "评测-财务内部", "is_public": False},
    }
    # 与种子空间一致的成员关系，保证权限语义相同
    member_defs = {
        "eval-rd-docs": [("user:bob", SpaceRole.EDITOR), ("user:admin", SpaceRole.OWNER)],
        "eval-finance-internal": [("user:alice", SpaceRole.OWNER), ("user:eve", SpaceRole.VIEWER)],
    }
    space_map: dict[str, uuid.UUID] = {}
    # manifest 里的空间名 → 评测空间 slug
    manifest_space_map = {
        "company-policy": "eval-company-policy",
        "rd-docs": "eval-rd-docs",
        "finance-internal": "eval-finance-internal",
    }
    async with factory() as session:
        admin_id = ids["user:admin"]
        for slug, spec in space_defs.items():
            space = Space(
                slug=slug,
                name=spec["name"],
                description="检索离线评测专用空间",
                is_public=spec["is_public"],
                requires_review=False,
                embedding_model=embedder.name,
                embedding_dim=embedder.dim,
                created_by=admin_id,
            )
            session.add(space)
            await session.flush()
            space_map[slug] = space.id
            for user_key, role in member_defs.get(slug, []):
                session.add(SpaceMember(space_id=space.id, user_id=ids[user_key], role=role))
        await session.commit()

    manifest = json.loads((corpus_dir / "manifest.json").read_text(encoding="utf-8"))
    chunk_counts: dict[str, int] = {}
    services = IngestServices(
        parser=TextParser(), embedder=embedder, storage=storage, settings=settings
    )
    for entry in manifest:
        markdown = (corpus_dir / entry["file"]).read_text(encoding="utf-8")
        key = await storage.save(markdown.encode("utf-8"), ".md")
        async with factory() as session:
            document = Document(
                space_id=space_map[manifest_space_map[entry["space"]]],
                title=Path(entry["file"]).stem,
                file_name=entry["file"],
                mime_type="text/markdown",
                storage_key=key,
                sha256=uuid.uuid4().hex,
                size_bytes=len(markdown),
                status=DocStatus.QUEUED,
                visibility=Visibility(entry["visibility"]),
                department_ids=[ids[d] for d in entry["dept_ids"]],
                clearance=Clearance(entry["clearance"]),
                uploaded_by=ids["user:admin"],
            )
            session.add(document)
            await session.flush()
            job = IngestJob(
                document_id=document.id,
                status=JobStatus.QUEUED,
                max_attempt=1,
                not_before=datetime.now(UTC),
            )
            session.add(job)
            await session.commit()

            job.status = JobStatus.RUNNING
            job.locked_by = "eval-worker"
            await session.commit()
            from app.ingest.repository import ClaimedJob

            await run_pipeline(
                engine,
                services,
                ClaimedJob(
                    id=job.id,
                    document_id=document.id,
                    attempt=1,
                    max_attempt=1,
                    locked_by="eval-worker",
                ),
            )
            await session.refresh(document)
            chunk_counts[document.title] = document.chunk_count
    return chunk_counts


async def build_scopes(engine: AsyncEngine, users: list[str]) -> dict[str, AccessScope]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    scopes: dict[str, AccessScope] = {}
    async with factory() as session:
        for username in users:
            user = (
                await session.execute(select(User).where(User.username == username))
            ).scalar_one()
            scopes[username] = await load_access_scope(session, user)
    return scopes


async def all_space_ids(engine: AsyncEngine) -> list[uuid.UUID]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        rows = await session.execute(select(Space.id).where(Space.slug.like("eval-%")))
        return list(rows.scalars())


def dcg(gains: list[float]) -> float:
    return sum(gain / math.log2(i + 2) for i, gain in enumerate(gains))


def grade_hit(result: RetrievalResult, case: Case, top_k: int) -> tuple[float, float, float]:
    """返回 (hit@k, rr, ndcg 增益列表)。"""
    gains: list[float] = []
    first_rank = 0.0
    for i, hit in enumerate(result.hits, start=1):
        if hit.title != case.expect_title:
            gains.append(0.0)
            continue
        if first_rank == 0.0:
            first_rank = 1.0 / i
        # 合并短节后，小节标题保留在正文里，所以 heading_path 与正文都检查
        in_section = case.expect_section in hit.heading_path or (case.expect_section in hit.content)
        rel = 2.0 if case.expect_section and in_section else 1.0
        gains.append(rel)
    hit_at_k = 1.0 if first_rank > 0 else 0.0
    # 理想排序：命中的小节排第一，同文档其他分块紧随其后
    ideal_len = min(top_k, len(gains))
    ideal_full = ([2.0] + [1.0] * (top_k - 1))[: max(ideal_len, 1)]
    idcg = dcg(ideal_full) or 1.0
    return hit_at_k, first_rank, dcg(gains) / idcg


async def run_mode(
    retriever: HybridRetriever,
    scopes: dict[str, AccessScope],
    space_ids: list[uuid.UUID],
    cases: list[Case],
    mode: str,
    channels: tuple[str, ...],
    with_rerank: bool,
    top_k: int,
) -> dict[str, float]:
    hits: list[float] = []
    rrs: list[float] = []
    ndcgs: list[float] = []
    deny_violations = 0
    latencies: list[float] = []
    for case in cases:
        scope = scopes[case.user]
        started = time.perf_counter()
        try:
            result = await retriever.search(
                [QuerySpec(text=case.query)],
                scope,
                space_ids,
                top_k=top_k,
                with_rerank=with_rerank,
                channels=channels,
            )
        except Exception as exc:
            logger.warning("eval_case_failed", case=case.id, mode=mode, error=str(exc))
            hits.append(0.0)
            rrs.append(0.0)
            ndcgs.append(0.0)
            continue
        latencies.append((time.perf_counter() - started) * 1000)
        if case.type == "deny":
            titles = {hit.title for hit in result.hits}
            if case.expect_title in titles:
                deny_violations += 1
            continue
        hit, rr, ndcg = grade_hit(result, case, top_k)
        hits.append(hit)
        rrs.append(rr)
        ndcgs.append(ndcg)

    hit_cases = [c for c in cases if c.type == "hit"]
    return {
        "hit_at_k": sum(hits) / max(len(hit_cases), 1),
        "mrr": sum(rrs) / max(len(hit_cases), 1),
        "ndcg": sum(ndcgs) / max(len(hit_cases), 1),
        "deny_violations": float(deny_violations),
        "p50_ms": statistics.median(latencies) if latencies else 0.0,
        "p95_ms": (
            statistics.quantiles(latencies, n=20)[18]
            if len(latencies) >= 20
            else max(latencies, default=0.0)
        ),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="检索离线评测")
    parser.add_argument("--corpus", type=Path, default=Path("evals/corpus"))
    parser.add_argument("--cases", type=Path, default=Path("evals/datasets/retrieval_cases.jsonl"))
    parser.add_argument("--offline", action="store_true", help="使用确定性假实现，不调用真实模型")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--report-dir", type=Path, default=Path("evals/reports"))
    args = parser.parse_args()

    setup_logging()
    settings = get_settings()
    engine = create_async_engine(settings.database.url)

    embedder: Embedder
    reranker: Reranker
    rerank_available = True
    if args.offline or not settings.embedding.api_key:
        if not args.offline:
            print("未配置 EMBEDDING__API_KEY，自动切换到离线模式")
        embedder = FakeEmbedder(dim=settings.embedding.dim)
        # 假重排器按字符重叠打分，离线也能跑"混合加重排"这一档
        reranker = FakeReranker()
        rerank_available = True
    else:
        embedder = OpenAICompatibleEmbedder(settings)
        reranker = HttpReranker(settings)
        rerank_available = bool(settings.rerank.api_key)

    chunk_counts = await seed_corpus(
        engine, settings, embedder, args.corpus, Path("./data/eval-raw")
    )
    users = sorted({case.user for case in load_cases(args.cases)})
    scopes = await build_scopes(engine, users)
    space_ids = await all_space_ids(engine)
    cases = load_cases(args.cases)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    retriever = HybridRetriever(factory, embedder, reranker, settings)

    print(f"语料分块数：{chunk_counts}")
    hit_count = sum(1 for c in cases if c.type == "hit")
    deny_count = sum(1 for c in cases if c.type == "deny")
    rows: dict[str, dict[str, float]] = {}
    for mode, channels, with_rerank in MODES:
        if with_rerank and not rerank_available:
            rows[mode] = {"skipped": 1.0}
            continue
        rows[mode] = await run_mode(
            retriever,
            scopes,
            space_ids,
            cases,
            mode,
            channels,
            with_rerank,
            args.top_k,
        )

    report_lines = [
        "# 检索离线评测报告",
        "",
        f"- 生成时间：{datetime.now(UTC).isoformat()}",
        f"- Embedding：{embedder.name}",
        f"- Rerank：{reranker.name}（{'启用' if rerank_available else '未启用'}）",
        f"- 用例数：{len(cases)}",
        f"- 命中用例：{hit_count}，越权用例：{deny_count}",
        f"- Top-K：{args.top_k}",
        "",
        "| 模式 | Hit@K | MRR | nDCG | 越权 | p50(ms) | p95(ms) |",
        "|---|---|---|---|---|---|---|",
    ]
    for mode, metrics in rows.items():
        if metrics.get("skipped"):
            report_lines.append(f"| {mode} | — | — | — | — | — | — |")
            continue
        row = (
            f"| {mode} | {metrics['hit_at_k']:.3f} | {metrics['mrr']:.3f} | {metrics['ndcg']:.3f} "
            f"| {int(metrics['deny_violations'])} "
            f"| {metrics['p50_ms']:.0f} | {metrics['p95_ms']:.0f} |"
        )
        report_lines.append(row)
    report = "\n".join(report_lines) + "\n"
    print(report)

    args.report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    report_path = args.report_dir / f"retrieval_eval_{stamp}.md"
    report_path.write_text(report, encoding="utf-8")
    # JSON 供门禁脚本读取（hybrid_rerank 的 p95 与越权计数）
    json_path = args.report_dir / f"retrieval_eval_{stamp}.json"
    json_path.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(UTC).isoformat(),
                "embedding": embedder.name,
                "rerank": reranker.name,
                "top_k": args.top_k,
                "modes": rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"报告已写入 {report_path} 与 {json_path}")

    total_chunks = await _count_chunks(engine)
    print(f"当前分块总数：{total_chunks}")

    if isinstance(embedder, OpenAICompatibleEmbedder):
        await embedder.aclose()
    if isinstance(reranker, HttpReranker):
        await reranker.aclose()
    await engine.dispose()


async def _count_chunks(engine: AsyncEngine) -> int:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        value = await session.scalar(select(func.count()).select_from(Chunk))
        return int(value or 0)


if __name__ == "__main__":
    asyncio.run(main())
