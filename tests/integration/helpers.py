"""集成测试共享的语料装配：四份文档覆盖权限回归矩阵。"""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.db.models import Document, IngestJob, Space
from app.db.models.enums import Clearance, DocStatus, JobStatus, Visibility
from app.ingest.parser import TextParser
from app.ingest.pipeline import IngestServices, run_pipeline
from app.ingest.repository import ClaimedJob
from app.services.storage import LocalStorage
from tests.fakes import FakeEmbedder

# 与 07 · 权限回归矩阵同构的语料
DOCS: list[dict[str, object]] = [
    {
        "slug": "company-policy",
        "title": "员工手册",
        "content": (
            "# 员工手册\n\n## 入职流程\n\n新员工入职需要在三个工作日内完成 OA 账号开通，\n"
            "并在人力资源部领取工牌与门禁卡，签订保密协议后进入试用期。\n"
            "试用期为三个月，期满考核合格后正式转正，转正前需要完成入职培训，\n"
            "培训内容涵盖公司制度、信息安全与岗位职责。\n"
            "入职材料包括身份证复印件、学历证明与体检报告，由人事专员统一归档保管。\n\n"
            "## 考勤规定\n\n标准工作时间为九点到十八点，午休一小时，\n"
            "迟到超过三次将影响当月绩效，请按时打卡。\n"
            "请假需要提前一个工作日在系统提交，超过三天的病假需要附上医院证明，由部门负责人审批。\n"
            "加班需要事先申请，调休应在三个月内使用完毕，未使用的调休不折算工资。"
        ),
        "space": "company-policy",
        "visibility": Visibility.PUBLIC,
        "dept_ids": [],
        "clearance": Clearance.INTERNAL,
        "uploader": "user:admin",
    },
    {
        "slug": "ops-faq",
        "title": "运维 FAQ",
        "content": (
            "# 运维常见问题\n\n## VPN 配置\n\n远程办公需要先安装 VPN 客户端，\n"
            "使用企业邮箱申请令牌，连接地址与端口见内网公告，失败时联系运维值班。\n"
            "海外办公节点需要单独申请权限，审批通过后令牌有效期为九十天。\n\n"
            "## 代码仓库\n\n研发中心的代码统一托管在内网仓库，新项目需要先申请仓库空间与权限。"
        ),
        "space": "rd-docs",
        "visibility": Visibility.DEPARTMENT,
        "dept_ids": ["dept:rd-center"],
        "clearance": Clearance.INTERNAL,
        "uploader": "user:admin",
    },
    {
        "slug": "budget-rule",
        "title": "预算管理办法",
        "content": (
            "# 预算管理办法\n\n## 预算编制\n\n各部门于每年十月提交下一年度预算，\n"
            "由财务部汇总审核后报管理层批准，预算调整需要书面说明理由。\n"
            "预算编制包括人员费用、市场费用、采购费用与运营费用四大类。\n\n"
            "## 保密要求\n\n预算数据属于秘密级资料，仅限授权人员查阅，泄露将追究责任。\n"
            "预算讨论文档不得通过个人渠道传输，对外提供预算口径数据需要审批。"
        ),
        "space": "finance-internal",
        "visibility": Visibility.DEPARTMENT,
        "dept_ids": ["dept:finance"],
        "clearance": Clearance.CONFIDENTIAL,
        "uploader": "user:alice",
    },
    {
        "slug": "bob-notes",
        "title": "bob 的笔记",
        "content": (
            "# 个人备忘\n\n## 部署步骤\n\n部署 kb-agent 需要先启动数据库容器，\n"
            "然后执行迁移脚本，最后启动 api 与 worker 进程，注意端口占用冲突。"
        ),
        "space": "rd-docs",
        "visibility": Visibility.OWNER,
        "dept_ids": [],
        "clearance": Clearance.INTERNAL,
        "uploader": "user:bob",
    },
]


async def _align_all_spaces(db: AsyncSession, demo: dict, embedder: FakeEmbedder) -> None:
    for slug in ("company-policy", "rd-docs", "finance-internal"):
        space = await db.get(Space, demo[f"space:{slug}"])
        assert space is not None
        space.embedding_model = embedder.name
        space.embedding_dim = embedder.dim
    await db.commit()


async def _ingest_doc(
    engine: AsyncEngine,
    db: AsyncSession,
    demo: dict,
    storage: LocalStorage,
    settings: Settings,
    embedder: FakeEmbedder,
    spec: dict[str, object],
) -> None:
    key = await storage.save(str(spec["content"]).encode("utf-8"), ".md")
    document = Document(
        space_id=demo[f"space:{spec['space']}"],
        title=str(spec["title"]),
        file_name=f"{spec['slug']}.md",
        mime_type="text/markdown",
        storage_key=key,
        sha256="0" * 64,
        size_bytes=len(str(spec["content"])),
        status=DocStatus.QUEUED,
        visibility=spec["visibility"],
        department_ids=[demo[d] for d in spec["dept_ids"]],
        clearance=spec["clearance"],
        uploaded_by=demo[str(spec["uploader"])],
    )
    db.add(document)
    await db.flush()
    job = IngestJob(
        document_id=document.id,
        status=JobStatus.QUEUED,
        max_attempt=3,
        not_before=datetime.now(UTC),
    )
    db.add(job)
    await db.commit()
    services = IngestServices(
        parser=TextParser(), embedder=embedder, storage=storage, settings=settings
    )
    job.status = JobStatus.RUNNING
    job.locked_by = "w0"
    await db.commit()
    await run_pipeline(
        engine,
        services,
        ClaimedJob(id=job.id, document_id=document.id, attempt=1, max_attempt=3, locked_by="w0"),
    )


async def build_corpus(
    engine: AsyncEngine,
    db: AsyncSession,
    demo: dict,
    tmp_path: Path,
    settings: Settings,
) -> FakeEmbedder:
    """入库四份语料，返回假向量化器。"""
    embedder = FakeEmbedder()
    await _align_all_spaces(db, demo, embedder)
    storage = LocalStorage(str(tmp_path))
    for spec in DOCS:
        await _ingest_doc(engine, db, demo, storage, settings, embedder, spec)
    return embedder
