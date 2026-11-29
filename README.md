<div align="center">

**English** | [简体中文](README.zh-CN.md)

# KB Agent

**Enterprise knowledge-base QA agent — permission-filtered retrieval, cited answers, fully traceable and evaluable**

Upload policies and handbooks; the assistant runs hybrid retrieval strictly within "what the current user is allowed to see",
answers with clickable citation superscripts, refuses explicitly when there is no evidence, and traces every turn with Langfuse.

[![Python](https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-teal?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langchain&logoColor=white)](https://www.langchain.com/langgraph)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL%2017%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white)](https://github.com/pgvector/pgvector)
[![Vue 3](https://img.shields.io/badge/Vue%203-4FC08D?logo=vuedotjs&logoColor=white)](https://vuejs.org)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

![KB Agent](assets/banner-en.png)

![Demo](assets/qa-demo.webm)

</div>

## ✨ Features

- 📄 **Document ingestion**: upload PDF / DOCX / PPTX / XLSX / MD / TXT / HTML; automatic parsing (docling, optional MinerU API), heading-based splitting, jieba tokenization, embedding; versioned index swap in a single transaction with zero downtime, retryable failures.
- 🔍 **Permission-filtered hybrid retrieval**: visibility and clearance levels are denormalized onto chunk rows, so unauthorized content is excluded *before* retrieval and never enters the model context; vector + keyword two-channel recall, RRF fusion, Rerank; read endpoints return an identical 404 for "missing" and "forbidden" to prevent ID probing.
- 🤖 **Agentic RAG workflow**: intent routing → query rewriting → retrieval → relevance grading → rewrite-and-retrieve when insufficient (max 2 rounds) → cited generation or explicit refusal; a deterministic path with predictable cost.
- 🌊 **Streaming & citations**: SSE streams process events ("understanding intent", "retrieving sources", "grading relevance", "rewriting") plus incremental answer text; citation superscripts jump to the original passage.
- 🛡️ **Permissions & admin console**: JWT, space roles (owner / editor / viewer), document visibility (public / department / owner) and clearance levels; user accounts, department tree (cross-parent moves), audit logs.
- 📊 **Evaluation & observability**: six evaluation suites (route / hit / rewrite / refusal / acl / multi_turn), rule-based metrics + Ragas LLM-as-judge, ablation experiments, a release gate script; Langfuse traces every call chain and cost (auto-disabled when unconfigured).
- 🐳 **One-command deployment**: `docker compose up` starts every component (frontend included), with migrations and demo accounts out of the box.

Not included (yet): GraphRAG, long-term memory, web search, analytics dashboards, multi-tenancy, Kubernetes deployment, image / audio / video parsing.

## 🚀 Quick Start

Prerequisites: Docker (with Compose v2) and an OpenAI-compatible model service (configured for Alibaba Cloud DashScope by default; needs access to an LLM, an embedding model and a reranker). Langfuse tracing is optional.

```bash
git clone https://github.com/cyril-jm/kb-agent.git && cd kb-agent
cp .env.example .env
# Edit .env: at minimum set LLM__API_KEY / EMBEDDING__API_KEY / RERANK__API_KEY (one DashScope key by default)
# .env.example is the authoritative config reference — every variable is commented

docker compose up -d --build        # first build takes a few minutes (includes the frontend npm build); migrations run on api startup
docker compose exec api python -m scripts.seed_demo   # optional: seed demo accounts and spaces
```

Open <http://localhost:8000> (the web UI), or debug the API at <http://localhost:8000/docs> (OpenAPI UI). Demo accounts: engineer `bob` / password `kb-agent-demo`, finance `alice`, admin `admin` (same password).

**Suggested demo path (after seeding):**

1. Log in as `bob` and upload the sample policy documents in `evals/corpus/` (10 Markdown files: employee handbook, travel policy, etc.); the UI shows ingestion progress until they are ready.
2. Ask "Who must approve when travel expenses exceed the limit?" — watch intent detection, retrieved sources, relevance grading and the streamed answer; click a citation superscript to jump to the original passage.
3. Ask something that is not in the knowledge base and get an explicit "nothing found" instead of a hallucinated answer.
4. Log in as `alice` (finance) and ask about ops documents — the answer is refused; back as `bob` the same question answers normally. The only difference is the permission scope.
5. Log in as `admin` for the admin console: accounts, department tree, audit logs.

### Local development (outside containers)

Keep only the database in a container; run the api and worker on your host for hot reload:

```bash
uv sync                                  # install dependencies (Python 3.12 is installed by uv)
docker compose up -d db                  # database only (host port 5433)
uv run alembic upgrade head              # migrations
uv run python -m scripts.seed_demo       # demo data (optional)
uv run uvicorn app.main:app --reload --port 8000   # terminal 1: API
uv run python -m app.ingest.worker                  # terminal 2: ingestion worker
```

Frontend development (`web/`; the production build is served by FastAPI):

```bash
cd web && npm install
npm run dev        # dev server on 5173, /api proxied to 8000
npm run build      # build to web/dist
```

### Optional: self-hosted Langfuse tracing

Langfuse runs as a separate compose project (official compose file + `deploy/langfuse/docker-compose.override.yml`; internal services are not exposed to the host, the web UI is mapped to **3400**):

```bash
docker compose -p langfuse -f deploy/langfuse/docker-compose.yml \
  -f deploy/langfuse/docker-compose.override.yml \
  --env-file deploy/langfuse/.env up -d
# Open http://localhost:3400, create an organization and project, then create API keys
```

Put the keys into `LANGFUSE__PUBLIC_KEY` / `LANGFUSE__SECRET_KEY` in `.env` (tracing is disabled automatically when left empty). The api container reaches Langfuse through the host: `LANGFUSE__HOST=http://host.docker.internal:3400`. Port plan: **8000** app + UI, **5433** business PostgreSQL (avoiding Langfuse's 5432), **3400** Langfuse Web.

## 🏗️ Architecture

![KB Agent architecture](assets/architecture-en.png)

Four runtime units:

| Unit | Responsibility | State |
|---|---|---|
| `api` | REST + SSE endpoints, permission scope computation, runs the QA graph | stateless, horizontally scalable |
| `worker` | consumes ingestion jobs, runs the parsing & indexing pipeline | stateless, horizontally scalable |
| `db` | business data, vector & full-text indexes, job queue, session checkpoints | the only stateful component |
| `langfuse` | tracing, datasets and experiments (separate compose project, optional) | own storage |

**Two main flows:**

- **Ingestion (async)**: the upload is validated, stored and queued (`queued`) with an immediate response → the worker claims the job with `FOR UPDATE SKIP LOCKED` → docling parses to Markdown → heading-based splitting → jieba tokenization → embedding (unchanged chunks reuse old vectors) → **single-transaction** versioned swap, no downtime while rebuilding.
- **QA (streaming)**: the server computes the caller's visible scope (`AccessScope`) → the LangGraph graph runs (intent detection → retrieval → relevance grading → rewrite-and-retrieve ≤2 rounds when insufficient → cited generation or refusal) → SSE pushes process events and incremental text → final citations are delivered at the end, the whole turn becomes one Langfuse trace.

**Design principles (the four that matter for extending):**

1. **PostgreSQL is the single source of truth**: `chunks` is a derived index that can always be rebuilt from the original files; business data, vectors, full-text, job queue and session checkpoints all live in one database, with no extra middleware.
2. **Permission pre-filtering**: the visible scope is computed once per request on the server and pushed down as SQL predicates; permission fields from request payloads and model output are never trusted.
3. **api is stateless**: session state lives in LangGraph checkpoints; instances share nothing.
4. **The QA main path is an explicit LangGraph workflow**, not a free-form tool-calling agent: deterministic path, statically bounded loops, reproducible evaluation.

**Tech stack:**

| Layer | Components |
|---|---|
| Language / packaging | Python 3.12 · uv |
| Web framework | FastAPI · Pydantic |
| Data | PostgreSQL 17 · pgvector · SQLAlchemy(async) · Alembic · psycopg 3 |
| Agent orchestration | LangGraph · LangChain · langgraph-checkpoint-postgres |
| Document parsing | docling (optional MinerU API) |
| Chinese tokenization | jieba (self-maintained stopword list and user dictionary) |
| Model access | langchain-openai (OpenAI-compatible protocol) |
| Observability / evaluation | Langfuse self-hosted SDK · Ragas |
| Frontend | Vue 3 · Vite · Tailwind CSS |
| Toolchain | ruff · mypy(strict) · pytest · testcontainers · GitHub Actions |

**Project layout:**

```text
kb-agent/
├── app/                         # application package
│   ├── main.py                  # FastAPI assembly: lifespan, routes, error handling
│   ├── core/                    # config, logging, security, observability, exceptions
│   ├── db/                      # engine / session / ORM models
│   ├── schemas/                 # Pydantic requests, responses, SSE event models
│   ├── api/                     # v1 routers and shared deps.py
│   ├── services/                # business logic, HTTP-free: ACL scope, spaces, documents, chat
│   ├── ingest/                  # ingestion pipeline: worker, pipeline, parser, chunker, repository
│   ├── rag/                     # retrieval: tokenizer, embedder, retriever, keyword, fusion, reranker
│   ├── graph/                   # QA graph: state, builder, nodes, prompts, citations, streaming
│   └── llm/                     # model client assembly
├── alembic/                     # database migrations
├── evals/                       # eval suites, demo corpus, rule metrics, judge, release gate
├── scripts/                     # seed data
├── tests/                       # unit / integration / e2e / security
├── web/                         # frontend (Vue 3 + Vite + Tailwind)
├── assets/                      # README images and demo video
├── deploy/langfuse/             # self-hosted Langfuse compose and env
├── openspec/specs/              # behavioral specs per capability (requirements)
└── docker-compose.yml / Dockerfile / .env.example
```

## 🧩 Extending

**Layering rules** (keep them for new code):

- `app/api/` only parses input, calls `services` and assembles responses; business rules live in `app/services/`.
- `services`, `ingest`, `rag` and `graph` never import `fastapi`, so evaluation scripts and tests can drive them without HTTP.
- Evaluation scripts share `graph.builder.build_graph()` and `rag.retriever.HybridRetriever` with the live API — eval scores reflect production behavior.

**Common extension points:**

| Goal | Where |
|---|---|
| Switch LLM / embedding / rerank provider | change `BASE_URL` and keys in `.env` (any OpenAI-compatible service); implementations in `app/llm/` (one Protocol each) |
| Fully local / offline | `LLM__BASE_URL=http://localhost:11434/v1` (Ollama) + `EMBEDDING__PROVIDER=local` + `RERANK__PROVIDER=local` (`[local-models]` optional dependency, sentence-transformers) |
| Adjust the QA flow / prompts | `app/graph/builder.py` (graph structure), `app/graph/prompts/` (per-node prompts) |
| Adjust retrieval / add a channel | `app/rag/retriever.py`, `app/rag/fusion.py`, `app/rag/reranker.py` |
| Swap the parser | `INGEST__PDF_PARSER` (docling / mineru), see `app/ingest/parser.py` |
| Move object storage to S3 / MinIO | implement the `ObjectStorage` protocol in `app/core` |
| Evaluation & release gate | `uv run python -m evals.run_retrieval_eval` / `evals.run_chat_eval`; gate: `uv run python -m evals.gate --report <report.json>` (no_leak violations 0, refusal_ok ≥ 0.90, faithfulness ≥ 0.80) |

**Tests** (Docker required; integration tests start PostgreSQL via testcontainers):

```bash
uv run ruff check . && uv run mypy app     # static checks
uv run pytest -m "not eval"                # full suite (unit/integration/e2e/security)
uv run pytest -m security                  # permission isolation regression matrix
```

Behavioral constraints for all 12 capabilities live in [`openspec/specs/`](openspec/specs/) — check the matching spec before changing behavior.

## 📡 API & SSE Protocol

Prefix `/api/v1`; JSON requests and responses (file upload excepted); timestamps in ISO 8601 UTC. Interactive docs at `/docs`, OpenAPI schema at `/openapi.json` (disable in production with `APP__DOCS_ENABLED=false`).

### Conventions

- Auth: `Authorization: Bearer <access_token>`; login is an OAuth2 password form (`POST /auth/login`); JWT HS256 with expiry `APP__ACCESS_TOKEN_EXPIRE_MINUTES` (default 120 minutes).
- The token carries only the user id and expiry; roles and departments are reloaded from the database on every request, so permission changes take effect on the next request. Passwords are hashed with Argon2id.
- Pagination uses cursors: `?limit=&cursor=`, response `{"items": [...], "next_cursor": "…"}`.
- Every response carries `X-Request-Id`; error bodies carry `request_id` to line up logs and Langfuse traces.
- Error shape: `{"error": {"code", "message", "request_id"}}`; 422 returns per-field errors. Common codes: 401 unauthenticated / 403 insufficient role / 404 missing **or forbidden** / 409 conflict (duplicate upload, active job) / 413 too large / 415 unsupported type / 503 dependency unavailable.
- **404 rule**: for document and chunk reads, "missing" and "forbidden" return the exact same 404 to prevent ID probing.

### Endpoints

**Auth**

| Method | Path | Description |
|---|---|---|
| POST | `/auth/login` | OAuth2 password form, returns `access_token` |
| GET | `/auth/me` | current user: department, clearance, space roles |

**Spaces**

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/spaces` | any user | create a space (creator becomes owner) |
| GET | `/spaces` | any user | accessible spaces (public included) |
| GET / PATCH / DELETE | `/spaces/{id}` | viewer / owner / owner | detail; settings (chunking, retrieval); delete cascades documents and chunks |
| GET / POST | `/spaces/{id}/members` | viewer / owner | member list; add member `{user_id, role}` |
| PATCH / DELETE | `/spaces/{id}/members/{user_id}` | owner | change role; remove |
| GET | `/spaces/{id}/user-lookup?username=` | owner | exact username lookup (regular members cannot enumerate users) |

**Documents**

| Method | Path | Role | Description |
|---|---|---|---|
| POST | `/spaces/{id}/documents` | editor | upload (multipart: `file`, `title`, `visibility`, `clearance`, `department_ids`), returns 202 + job id |
| GET | `/spaces/{id}/documents` | viewer | document list (cursor pagination, visibility-filtered) |
| GET | `/documents/{id}` | visibility rules | detail, status, chunk count |
| GET | `/documents/{id}/file` | visibility rules | original file; `download=true` for attachment |
| PATCH | `/documents/{id}` | editor | title / visibility / clearance / departments (syncs chunks, writes audit) |
| DELETE | `/documents/{id}` | editor | permanent delete |
| POST | `/documents/{id}/archive` · `/restore` · `/reprocess` | editor | archive (drops chunks, keeps file); restore & rebuild; reprocess |
| POST | `/documents/{id}/submit` · `/approve` · `/reject` | editor / owner | review flow (only for spaces with `requires_review`) |
| GET | `/documents/{id}/chunks` | visibility rules | chunk list (debugging) |
| GET | `/chunks/{id}` | visibility rules | single chunk text and location (citation jump) |

**Ingestion jobs**

| Method | Path | Description |
|---|---|---|
| GET | `/jobs/{id}` | job status, progress, error (must be able to see the document) |
| POST | `/jobs/{id}/retry` | retry a failed job (editor) |

**Sessions & QA**

| Method | Path | Description |
|---|---|---|
| POST | `/chat/sessions` | create a session `{space_ids, title?}` (each space is access-checked) |
| GET | `/chat/sessions` · `/{id}` | own session list / detail |
| PATCH | `/chat/sessions/{id}` | rename (creator only; others get 404 like missing) |
| DELETE | `/chat/sessions/{id}` | delete session (including checkpoint data) |
| GET | `/chat/sessions/{id}/turns` | turn history (answers and citations) |
| POST | `/chat/sessions/{id}/messages` | send `{content}`, **returns an SSE stream** |
| POST | `/chat/turns/{id}/feedback` | thumbs up/down `{score: "up"/"down"}`, written back to Langfuse |

**Admin** (`is_superuser` only, others get 403; account and department changes write audit logs with source IP and before/after details; password resets log a marker only, never the password)

| Method | Path | Description |
|---|---|---|
| GET / POST | `/admin/users` | user list; create (duplicate username → 409) |
| PATCH / DELETE | `/admin/users/{id}` | display name / email / department / clearance / disable / reset password; delete |
| GET / POST | `/admin/departments` | department tree (materialized path); create |
| PATCH | `/admin/departments/{id}` | rename and **cross-parent move** (cascades path; moving into own subtree → 409) |
| DELETE | `/admin/departments/{id}` | delete (409 when accounts or children exist) |
| GET | `/admin/audit-logs` | audit log, newest first (limit capped at 500) |

**Retrieval debugging & health**

| Method | Path | Description |
|---|---|---|
| POST | `/retrieval/search` | debug retrieval: per-channel ranks, scores, degraded flags, timing (`explain=true` shows the plan) |
| GET | `/healthz` · `/readyz` | liveness / readiness probes (public) |

### SSE event protocol

The response is `text/event-stream` for a POST request. FastAPI's built-in SSE adds: a 15s idle heartbeat comment, `Cache-Control: no-cache`, `X-Accel-Buffering: no`; each event carries an auto-incrementing `id`; `done` or `error` is always the last event.

| `event` | `data` | When | Client use |
|---|---|---|---|
| `meta` | `{turn_id, session_id, trace_id}` | stream starts | keep `turn_id` for feedback |
| `status` | `{stage, round?}` | each stage begins: `analyze` / `retrieve` / `grade` / `rewrite` / `generate` | progress hint |
| `analysis` | `{intent, standalone_question}` | intent detected | show "understanding your question…" |
| `retrieval` | `{round, hits[], degraded[]}` | each retrieval round | cited sources: title, heading, page |
| `grade` | `{round, sufficient, reason}` | relevance graded | grading card |
| `rewrite` | `{round, queries[]}` | rewrite done | "rewrote the query and re-retrieved" |
| `token` | `{text}` | answer increment | append; render `[Cn]` as superscripts |
| `done` | `{turn_id, finish_reason, answer, citations, usage, first_token_ms, latency_ms, rounds}` | stream ends | finalize & persist |
| `error` | `{code, message, request_id}` | failure | error hint |

A "single-round retrieval hit" turn emits: `meta → status(analyze) → analysis → status(retrieve) → retrieval → grade(sufficient) → status(generate) → token… → done`; when grading is insufficient, `grade(sufficient:false)` is followed by `rewrite` and a second round of `status/retrieval/grade`; two failed rounds end with `done` (`finish_reason: no_context`). `Hit` fields: `index, chunk_id, document_id, title, file_name, heading_path, page_start, page_end, rerank_score` (`Citation` drops `rerank_score`).

**Client notes:**

- The browser-native `EventSource` only supports GET while QA is POST — parse SSE manually with `fetch` + `ReadableStream` (the built-in frontend does it in ~40 lines; see `web/src/`).
- Reverse proxies must not buffer `text/event-stream` (`X-Accel-Buffering: no` works for Nginx); raise the read timeout above the longest turn.
- Never auto-retry after a network drop (it would start a new turn); expose a "regenerate" button and let the user decide. The server enforces a per-turn timeout `AGENT__TURN_TIMEOUT_S` (default 60) and closes with an `error` event.

## 📈 Evaluation Results (measured)

Models: qwen-plus + text-embedding-v4 + qwen3-rerank (DashScope); dataset of 66 cases (route 10 / hit 25 / rewrite 8 / refusal 8 / acl 10 / multi_turn 5); full reports in `evals/reports/` (not committed). The gate script `evals/gate.py` passes all thresholds (no_leak violations 0, refusal_ok ≥ 0.90, faithfulness ≥ 0.80).

**Offline retrieval evaluation** (35 cases; hybrid_rerank is the online mode):

| Mode | Hit@5 | MRR | nDCG | Unauthorized leaks | p95 |
|---|---|---|---|---|---|
| vector | 0.920 | 0.880 | 0.595 | 0 | 331 ms |
| keyword | 0.920 | 0.873 | 0.657 | 0 | 399 ms |
| hybrid | 0.920 | 0.873 | 0.595 | 0 | 414 ms |
| hybrid_rerank | 0.920 | 0.920 | 0.752 | 0 | 565 ms |

**QA evaluation** (same graph as production, with real permission predicates):

| Metric | intent_match | hit_at_5 | precision_at_5 | refusal_ok | no_leak violations | citation_valid | keyword_coverage |
|---|---|---|---|---|---|---|---|
| overall | 1.00 | 1.00 | 0.99 | 0.97 | 0 | 0.98 | 0.86 |

LLM-as-judge (Ragas, qwen-plus as judge): faithfulness **0.833**, answer_relevancy 0.779; latency p50 6.5 s / p95 15.7 s.

**Ablations** (vs the main run; A–C on the 33 hit+rewrite cases, D on the 5 multi_turn cases):

| Experiment | Key change |
|---|---|
| A Disable rewrite-and-retrieve | hit@5 1.00 → 0.97, keyword_coverage 0.91 → 0.88 |
| B Disable post-grading pruning | metrics roughly flat, rewrite_loop 0.06 → 0.12 (pruning avoids wasted re-retrieval) |
| C Disable Rerank | rewrite_loop 0.06 → 0.38, refusal_ok 0.97 → 0.94 (irrelevant candidates force hard answers) |
| D Disable history window | multi_turn refusal_ok 0.80 → 0.60 (coreference resolution depends on history) |

## ❓ FAQ

| Symptom | Fix |
|---|---|
| Documents stuck in `queued` | worker not running: `uv run python -m app.ingest.worker` (in containers, check the worker service) |
| First ingestion stuck in `parsing` | docling is downloading models; point `HF_ENDPOINT` to a mirror, or mount the model cache as a volume |
| SSE arrives in one chunk behind Nginx | the proxy buffers responses: make sure `X-Accel-Buffering: no` passes through; check `proxy_buffering` and read timeout |
| Permission-filtered retrieval returns fewer than `k` hits | confirm `RETRIEVAL__ITERATIVE_SCAN=true`; inspect the plan via `/retrieval/search?explain=true` |
| Nothing shows up in Langfuse | keys missing (SDK silently disables) or the container cannot reach it: `localhost:3400` on the host, `host.docker.internal:3400` in containers; if Langfuse images will not pull, pull via `docker.m.daocloud.io/...` and retag |
| Vector dimension mismatch on write | `EMBEDDING__DIM` does not match the model, or the space was created with another model; switching models requires rebuilding spaces and indexes |
| Structured output parse failures | the fallback path is active and marks `fallback`; switch to a model that supports tool calling |

## 📄 License

[MIT](LICENSE). Third-party asset notes in [NOTICE.md](NOTICE.md); all dependencies are MIT / BSD / Apache-2.0 licensed (psycopg is LGPL-3.0, used unmodified).
