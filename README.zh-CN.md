<div align="center">

[English](README.md) | **简体中文**

# KB Agent

**企业内部知识库问答 Agent —— 按权限检索、带引用回答、全程可评测**

上传制度、手册等文档，助手只在"当前用户可见的范围内"做混合检索，回答带可点击的引用角标，
没有依据时明确拒答，每一轮都有 Langfuse 全链路追踪。

[![Python](https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-teal?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langchain&logoColor=white)](https://www.langchain.com/langgraph)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL%2017%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white)](https://github.com/pgvector/pgvector)
[![Vue 3](https://img.shields.io/badge/Vue%203-4FC08D?logo=vuedotjs&logoColor=white)](https://vuejs.org)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

![KB Agent](assets/banner.png)

![问答演示](assets/qa-demo.webm)

</div>

## ✨ 功能

- 📄 **文档入库**：上传 PDF / DOCX / PPTX / XLSX / MD / TXT / HTML，自动解析（docling，可选 MinerU API）、标题切分、jieba 分词、向量化，单事务版本化切换，重建无空窗，失败可重试。
- 🔍 **权限预过滤的混合检索**：可见性与密级冗余到分块行，检索前就排除无权内容，越权内容不进入模型上下文；向量 + 关键词两路召回、RRF 融合、Rerank 重排；读取接口"无权"与"不存在"统一 404 防探测。
- 🤖 **Agentic RAG 工作流**：意图路由 → 查询改写 → 检索 → 切题评估 → 不足则改写重检（上限 2 轮）→ 带引用生成或明确拒答；路径确定、成本可预估。
- 🌊 **流式与引用**：SSE 输出"理解意图 / 检索来源 / 切题评估 / 改写重检"等过程事件与正文增量；引用角标点击跳回原文位置预览。
- 🛡️ **权限与管理后台**：JWT、空间成员角色（owner / editor / viewer）、文档可见性（公开 / 部门 / 本人）与密级；账号、部门树（跨父移动）、审计日志。
- 📊 **评测与可观测**：六类评测套件（route / hit / rewrite / refusal / acl / multi_turn）、规则指标 + Ragas LLM 判分、消融实验、上线门禁脚本；Langfuse 追踪调用链与成本（未配置自动关闭）。
- 🐳 **一键部署**：`docker compose up` 启动全部组件（含前端），迁移、演示账号开箱即用。

暂不包含：GraphRAG、长期记忆、联网检索、知识运营看板、多租户、Kubernetes 部署、图片 / 音视频解析。

## 🚀 快速开始

前置要求：Docker（含 Compose v2）、一个 OpenAI 兼容协议的模型服务（默认按阿里云百炼 DashScope 配置，需要 LLM / Embedding / Rerank 三个模型的访问权限）。Langfuse 追踪是可选的。

```bash
git clone https://github.com/cyril-jm/kb-agent.git && cd kb-agent
cp .env.example .env
# 编辑 .env：至少填 LLM__API_KEY / EMBEDDING__API_KEY / RERANK__API_KEY（三者默认同一个 DashScope Key）
# .env.example 是权威配置清单，每个变量都带注释

docker compose up -d --build        # 首次构建需几分钟（含前端 npm 构建）；api 启动时自动执行数据库迁移
docker compose exec api python -m scripts.seed_demo   # 可选：写入演示账号与空间
```

打开 <http://localhost:8000>（前端界面），也可以直接用 <http://localhost:8000/docs> 的 OpenAPI 界面调试接口。演示账号：研发工程师 `bob` / 密码 `kb-agent-demo`，财务 `alice`，管理员 `admin`（同样密码）。

**建议体验路径（seed 后）：**

1. `bob` 登录，上传 `evals/corpus/` 下的示例制度文档（员工手册、差旅管理办法等 10 篇 Markdown），前端显示入库进度直到文档就绪。
2. 问答页提问"差旅超标需要谁加签"——依次看到意图识别、检索来源、切题评估、流式回答，引用角标可点击跳原文。
3. 提一个库里没有的问题，得到明确的"没有找到相关内容"而不是硬编。
4. 切换 `alice`（财务）登录，问运维文档里的问题会被拒答；换回 `bob` 同一问题正常回答——差别只在权限范围。
5. `admin` 登录看管理后台：账号、部门树、审计日志。

### 本地开发（不进容器）

推荐只把数据库放进容器，api 和 worker 在本机跑，改代码可热重载：

```bash
uv sync                                  # 安装依赖（Python 3.12 由 uv 自动装）
docker compose up -d db                  # 只起数据库（本机端口 5433）
uv run alembic upgrade head              # 迁移
uv run python -m scripts.seed_demo       # 演示数据（可选）
uv run uvicorn app.main:app --reload --port 8000   # 终端 1：API
uv run python -m app.ingest.worker                  # 终端 2：入库 worker
```

前端独立开发（`web/`，生产构建产物由 FastAPI 托管）：

```bash
cd web && npm install
npm run dev        # 5173 端口，/api 代理到 8000
npm run build      # 构建到 web/dist
```

### 可选：Langfuse 自托管追踪

Langfuse 作为独立 compose 项目运行（官方 compose + `deploy/langfuse/docker-compose.override.yml`，内部服务不绑宿主端口，Web 映射到 **3400**）：

```bash
docker compose -p langfuse -f deploy/langfuse/docker-compose.yml \
  -f deploy/langfuse/docker-compose.override.yml \
  --env-file deploy/langfuse/.env up -d
# 打开 http://localhost:3400 注册组织与项目，创建 API Key
```

把 Key 填进 `.env` 的 `LANGFUSE__PUBLIC_KEY` / `LANGFUSE__SECRET_KEY`（留空则自动关闭追踪）。容器里的 api 经宿主机访问：`LANGFUSE__HOST=http://host.docker.internal:3400`。端口规划：**8000** 应用与前端、**5433** 业务 PostgreSQL（避开 Langfuse 的 5432）、**3400** Langfuse Web。

## 🏗️ 架构

![KB Agent 系统架构](assets/architecture.png)

运行时四个单元：

| 单元 | 职责 | 有无状态 |
|---|---|---|
| `api` | REST 与 SSE 接口、权限范围计算、调用问答图 | 无状态，可多实例 |
| `worker` | 消费入库任务，执行解析与索引管道 | 无状态，可多实例 |
| `db` | 业务数据、向量与全文索引、任务队列、会话检查点 | 唯一的有状态组件 |
| `langfuse` | 追踪、数据集与实验（独立 compose 项目，可选） | 自带存储 |

**两条主流程：**

- **入库（异步）**：上传校验落盘并写任务（`queued`）立即返回 → worker 用 `FOR UPDATE SKIP LOCKED` 领取 → docling 解析为 Markdown → 按标题层级切分 → jieba 分词 → Embedding（内容未变的分块复用旧向量）→ **单事务**版本化切换，重建无空窗。
- **问答（流式）**：按当前用户算出可见范围（`AccessScope`）→ LangGraph 图执行（意图识别 → 检索 → 切题评估 → 不足则改写重检 ≤2 轮 → 带引用生成或拒答）→ SSE 推送过程事件与正文增量 → 结束下发实际引用，整轮作为一个 trace 进 Langfuse。

**设计原则（影响二次开发的四条）：**

1. **PostgreSQL 是唯一可信来源**：`chunks` 是可随时从原始文件重建的派生索引；业务数据、向量、全文、任务队列、会话检查点一个库全承担，无外部中间件。
2. **权限预过滤**：可见范围只在服务端计算一次，翻译成 SQL 谓词下推到检索；请求参数与模型输出中的权限字段一律不采信。
3. **api 无状态**：会话状态在 LangGraph 检查点里，多实例不共享内存。
4. **问答主链路是显式 LangGraph 工作流**而非自由工具调用：路径确定、循环上限静态可控、评测可复现。

**目录结构：**

```text
kb-agent/
├── app/                         # 应用包
│   ├── main.py                  # FastAPI 装配：lifespan、路由、异常处理
│   ├── core/                    # 配置、日志、安全、可观测、业务异常
│   ├── db/                      # engine / session / ORM 模型
│   ├── schemas/                 # Pydantic 请求、响应、SSE 事件模型
│   ├── api/                     # 路由层（v1）与公共依赖 deps.py
│   ├── services/                # 业务逻辑，不依赖 HTTP：权限范围、空间、文档、会话编排
│   ├── ingest/                  # 入库管道：worker、pipeline、parser、chunker、repository
│   ├── rag/                     # 检索：tokenizer、embedder、retriever、keyword、fusion、reranker
│   ├── graph/                   # 问答图：state、builder、nodes、prompts、citations、streaming
│   └── llm/                     # 模型客户端装配
├── alembic/                     # 数据库迁移
├── evals/                       # 评测集、演示语料、规则指标、判分器、门禁脚本
├── scripts/                     # 种子数据
├── tests/                       # unit / integration / e2e / security
├── web/                         # 前端（Vue 3 + Vite + Tailwind）
├── assets/                      # README 配图与演示视频
├── deploy/langfuse/             # Langfuse 自托管 compose 与环境变量
├── openspec/specs/              # 各能力域的行为规格（需求约束）
└── docker-compose.yml / Dockerfile / .env.example
```

## 🧩 二次开发指南

**分层规则**（新增代码请保持）：

- `app/api/` 只做参数解析、调用 `services`、组装响应；业务规则写在 `app/services/`。
- `services`、`ingest`、`rag`、`graph` 不 import `fastapi`，保证评测脚本与测试可以脱离 HTTP 直接调用。
- 评测脚本与线上接口共用 `graph.builder.build_graph()` 和 `rag.retriever.HybridRetriever`，评测分数反映线上行为。

**常用扩展点：**

| 想做什么 | 改哪里 |
|---|---|
| 换 LLM / Embedding / Rerank 供应商 | `.env` 换 `BASE_URL` 与 Key（OpenAI 兼容协议即可）；实现见 `app/llm/`（各定义一个 Protocol） |
| 全本地运行（离线） | `LLM__BASE_URL=http://localhost:11434/v1`（Ollama）+ `EMBEDDING__PROVIDER=local` + `RERANK__PROVIDER=local`（`[local-models]` 可选依赖，sentence-transformers） |
| 调整问答流程 / 提示词 | `app/graph/builder.py`（图结构）、`app/graph/prompts/`（各节点提示词） |
| 调整检索 / 加新召回 | `app/rag/retriever.py`、`app/rag/fusion.py`、`app/rag/reranker.py` |
| 换解析器 | `INGEST__PDF_PARSER`（docling / mineru），扩展见 `app/ingest/parser.py` |
| 对象存储换 S3 / MinIO | 实现 `app/core` 里的 `ObjectStorage` 协议 |
| 评测与上线门禁 | `uv run python -m evals.run_retrieval_eval` / `evals.run_chat_eval`；门禁 `uv run python -m evals.gate --report <report.json>`（no_leak 违规 0、refusal_ok ≥ 0.90、faithfulness ≥ 0.80） |

**测试**（需要 Docker，integration 用 testcontainers 起 PostgreSQL）：

```bash
uv run ruff check . && uv run mypy app     # 静态检查
uv run pytest -m "not eval"                # 全量测试（unit/integration/e2e/security）
uv run pytest -m security                  # 权限隔离回归矩阵
```

系统行为约束（12 个能力域的规格）见 [`openspec/specs/`](openspec/specs/)，改动行为前先对照对应 spec。

## 📡 API 与 SSE 协议

前缀 `/api/v1`，请求响应均为 JSON（文件上传除外），时间 ISO 8601 UTC。交互式文档在 `/docs`，OpenAPI 描述在 `/openapi.json`（生产用 `APP__DOCS_ENABLED=false` 关闭）。

### 约定

- 认证：`Authorization: Bearer <access_token>`，登录走 OAuth2 密码表单（`POST /auth/login`），JWT HS256，有效期 `APP__ACCESS_TOKEN_EXPIRE_MINUTES`（默认 120 分钟）。
- Token 只含用户 id 与过期时间；角色与部门每次请求实时从库加载，权限调整下一次请求即生效。密码 Argon2id 存储。
- 分页用游标：`?limit=&cursor=`，响应 `{"items": [...], "next_cursor": "…"}`。
- 每个响应带 `X-Request-Id`，错误响应体带 `request_id`，与日志、Langfuse trace 对得上。
- 错误格式 `{"error": {"code", "message", "request_id"}}`；422 返回逐字段错误列表。常用码：401 未认证 / 403 角色不足 / 404 资源不存在**或无权读取** / 409 冲突（重复上传、已有活动任务）/ 413 超限 / 415 类型不支持 / 503 依赖不可用。
- **404 特殊规则**：读取文档与分块的接口，"不存在"与"无权读取"返回完全相同的 404，避免 id 探测。

### 端点一览

**认证**

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/auth/login` | OAuth2 密码表单，返回 `access_token` |
| GET | `/auth/me` | 当前用户：部门、可读密级、各空间角色 |

**空间**

| 方法 | 路径 | 角色 | 说明 |
|---|---|---|---|
| POST | `/spaces` | 登录 | 创建空间（创建者为 owner） |
| GET | `/spaces` | 登录 | 自己可访问的空间（含公开） |
| GET / PATCH / DELETE | `/spaces/{id}` | viewer / owner / owner | 详情；改配置（切分、检索参数）；删除级联文档与分块 |
| GET / POST | `/spaces/{id}/members` | viewer / owner | 成员列表；添加成员 `{user_id, role}` |
| PATCH / DELETE | `/spaces/{id}/members/{user_id}` | owner | 改角色；移除 |
| GET | `/spaces/{id}/user-lookup?username=` | owner | 按用户名精确查找账号（普通成员无权枚举用户） |

**文档**

| 方法 | 路径 | 角色 | 说明 |
|---|---|---|---|
| POST | `/spaces/{id}/documents` | editor | 上传（multipart：`file`、`title`、`visibility`、`clearance`、`department_ids`），返回 202 与任务 id |
| GET | `/spaces/{id}/documents` | viewer | 文档列表（游标分页，只含有权看到的） |
| GET | `/documents/{id}` | 可见性规则 | 详情、状态、分块数 |
| GET | `/documents/{id}/file` | 可见性规则 | 原始文件，`download=true` 时作附件 |
| PATCH | `/documents/{id}` | editor | 改标题 / 可见性 / 密级 / 授权部门（同步分块 + 审计） |
| DELETE | `/documents/{id}` | editor | 彻底删除 |
| POST | `/documents/{id}/archive` · `/restore` · `/reprocess` | editor | 归档（删分块留原件）；恢复重建；重新处理 |
| POST | `/documents/{id}/submit` · `/approve` · `/reject` | editor / owner | 审核流（仅开启 `requires_review` 的空间） |
| GET | `/documents/{id}/chunks` | 可见性规则 | 分块列表（调试） |
| GET | `/chunks/{id}` | 可见性规则 | 单个分块正文与位置（引用跳转） |

**入库任务**

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/jobs/{id}` | 任务状态、进度、错误信息（需对该文档可见） |
| POST | `/jobs/{id}/retry` | 重试失败任务（editor） |

**会话与问答**

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/chat/sessions` | 创建会话 `{space_ids, title?}`（逐个校验空间访问权） |
| GET | `/chat/sessions` · `/{id}` | 自己的会话列表 / 详情 |
| PATCH | `/chat/sessions/{id}` | 重命名（仅创建者，他人请求与不存在同样 404） |
| DELETE | `/chat/sessions/{id}` | 删除会话（含检查点数据） |
| GET | `/chat/sessions/{id}/turns` | 历史轮次（含回答与引用） |
| POST | `/chat/sessions/{id}/messages` | 发送消息 `{content}`，**SSE 流式返回** |
| POST | `/chat/turns/{id}/feedback` | 点赞点踩 `{score: "up"/"down"}`，回写 Langfuse 评分 |

**管理端**（仅 `is_superuser`，其余 403；账号与部门的增删改均写审计日志，含来源 IP 与字段 before/after，重置密码只记标记不落口令）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET / POST | `/admin/users` | 账号列表；创建（用户名重复 409） |
| PATCH / DELETE | `/admin/users/{id}` | 改显示名 / 邮箱 / 部门 / 密级 / 停用 / 重置密码；删除 |
| GET / POST | `/admin/departments` | 部门树（物化路径）；创建 |
| PATCH | `/admin/departments/{id}` | 重命名与**跨父移动**（级联改 path；目标为自身或后代 409） |
| DELETE | `/admin/departments/{id}` | 删除（有账号或下级 409） |
| GET | `/admin/audit-logs` | 审计日志倒序（limit 上限 500） |

**检索调试与健康**

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/retrieval/search` | 调试检索：各路排名、分数、降级标记、耗时（`explain=true` 看执行计划） |
| GET | `/healthz` · `/readyz` | 存活 / 就绪探针（公开） |

### SSE 事件协议

响应为 `text/event-stream`（POST 发起）。服务端用 FastAPI 内置 SSE：空闲 15s 心跳注释行、`Cache-Control: no-cache`、`X-Accel-Buffering: no`；每事件带自增 `id`；`done` 或 `error` 是最后一个事件。

| `event` | `data` | 时机 | 客户端用途 |
|---|---|---|---|
| `meta` | `{turn_id, session_id, trace_id}` | 流开始 | 记下 `turn_id` 用于反馈 |
| `status` | `{stage, round?}` | 每阶段开始：`analyze` / `retrieve` / `grade` / `rewrite` / `generate` | 过程提示 |
| `analysis` | `{intent, standalone_question}` | 意图识别完成 | 展示"理解为你想问…" |
| `retrieval` | `{round, hits[], degraded[]}` | 每轮检索完成 | 引用来源：标题、章节、页码 |
| `grade` | `{round, sufficient, reason}` | 切题评估完成 | 评估卡 |
| `rewrite` | `{round, queries[]}` | 改写完成 | "已改写检索词重试" |
| `token` | `{text}` | 正文增量 | 追加渲染，`[Cn]` 渲染为角标 |
| `done` | `{turn_id, finish_reason, answer, citations, usage, first_token_ms, latency_ms, rounds}` | 流结束 | 定稿保存 |
| `error` | `{code, message, request_id}` | 异常 | 错误提示 |

一轮"检索即切题"的问答在网络上依次是：`meta → status(analyze) → analysis → status(retrieve) → retrieval → grade(sufficient) → status(generate) → token… → done`；评估不足时在 `grade(sufficient:false)` 后出现 `rewrite` 与第二轮 `status/retrieval/grade`，两轮都不足以 `done`（`finish_reason: no_context`）结束。`Hit` 字段：`index, chunk_id, document_id, title, file_name, heading_path, page_start, page_end, rerank_score`（`Citation` 去掉 `rerank_score`）。

**客户端注意事项：**

- 浏览器原生 `EventSource` 只支持 GET，问答是 POST——用 `fetch` + `ReadableStream` 手动解析 SSE（内置前端实现约 40 行，可直接参考 `web/src/`）。
- 反向代理不要缓冲 `text/event-stream`（`X-Accel-Buffering: no` 对 Nginx 有效），读超时调大于最长一轮问答。
- 网络中断不要自动重发（会产生新一轮），界面上用"重新生成"由用户决定。服务端单轮总超时 `AGENT__TURN_TIMEOUT_S`（默认 60），超时发 `error` 事件并关闭。

## 📈 评测成果（实测）

模型：qwen-plus + text-embedding-v4 + qwen3-rerank（DashScope），数据集 66 条（route 10 / hit 25 / rewrite 8 / refusal 8 / acl 10 / multi_turn 5），报告全文见 `evals/reports/`（不入库）。门禁脚本 `evals/gate.py` 全部达标（no_leak 违规 0、refusal_ok ≥ 0.90、faithfulness ≥ 0.80）。

**检索离线评测**（35 用例，hybrid_rerank 为线上模式）：

| 模式 | Hit@5 | MRR | nDCG | 越权泄漏 | p95 |
|---|---|---|---|---|---|
| vector | 0.920 | 0.880 | 0.595 | 0 | 331 ms |
| keyword | 0.920 | 0.873 | 0.657 | 0 | 399 ms |
| hybrid | 0.920 | 0.873 | 0.595 | 0 | 414 ms |
| hybrid_rerank | 0.920 | 0.920 | 0.752 | 0 | 565 ms |

**问答评测**（与线上共用同一个图，含真实权限谓词）：

| 指标 | intent_match | hit_at_5 | precision_at_5 | refusal_ok | no_leak 违规 | citation_valid | keyword_coverage |
|---|---|---|---|---|---|---|---|
| overall | 1.00 | 1.00 | 0.99 | 0.97 | 0 | 0.98 | 0.86 |

LLM 判分（Ragas，qwen-plus 做裁判）：faithfulness **0.833**、answer_relevancy 0.779；延迟 p50 6.5 s / p95 15.7 s。

**消融实验**（与主跑对比；A–C 基于 hit+rewrite 33 条，D 基于 multi_turn 5 条）：

| 实验 | 关键变化 |
|---|---|
| A 关闭改写重检 | hit@5 1.00 → 0.97，keyword_coverage 0.91 → 0.88 |
| B 关闭切题裁剪 | 指标基本持平，rewrite_loop 0.06 → 0.12（裁剪减少无效重检） |
| C 关闭 Rerank | rewrite_loop 0.06 → 0.38，refusal_ok 0.97 → 0.94（无关候选进上下文导致硬答） |
| D 关闭历史窗口 | multi_turn refusal_ok 0.80 → 0.60（指代消解依赖历史） |

## ❓ 常见问题

| 现象 | 处理 |
|---|---|
| 上传后文档一直 `queued` | worker 没启动：`uv run python -m app.ingest.worker`（容器模式确认 worker 服务在跑） |
| 首次入库长时间停在 `parsing` | docling 在下载模型；设 `HF_ENDPOINT` 指向镜像站，或把 worker 模型缓存目录挂成卷 |
| SSE 经 Nginx 后整段才出现 | 代理在缓冲响应：确认 `X-Accel-Buffering: no` 已透传，检查 `proxy_buffering` 与读超时 |
| 带权限条件的检索少于 `k` 条 | 确认 `RETRIEVAL__ITERATIVE_SCAN=true`；用 `/retrieval/search` 的 `explain=true` 看执行计划 |
| Langfuse 里没有数据 | Key 未填（SDK 静默禁用）或容器内地址不通：本机 `localhost:3400`，容器内 `host.docker.internal:3400`；Langfuse 镜像拉不动可先 `docker pull docker.m.daocloud.io/...` 再重打标签 |
| 写入向量报维度不符 | `EMBEDDING__DIM` 与实际模型不一致，或空间是用另一模型建的；换模型需重建空间与索引 |
| 结构化输出解析失败 | 兜底逻辑已生效并打 `fallback` 标记；换用支持工具调用的模型 |

## 📄 许可证

[MIT](LICENSE)。第三方素材说明见 [NOTICE.md](NOTICE.md)；全部依赖为 MIT / BSD / Apache-2.0 许可（psycopg 为 LGPL-3.0，只调用不修改）。
