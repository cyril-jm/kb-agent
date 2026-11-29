# 入库管道（ingest-pipeline）

## Purpose

异步入库的执行机制：PostgreSQL 任务队列与 worker、解析、按标题切分、应用侧分词、向量化与版本化入库。核心约束：重建期间文档始终可检索、失败不影响旧版本。

## Requirements

### Requirement: 任务队列与并发领取
入库任务 SHALL 存储于 `ingest_jobs` 表，worker 以单条原子语句领取：`FOR UPDATE SKIP LOCKED` 保证多 worker 互不等待且不重复领取；同一文档 SHALL 同时最多只有一个 queued/running 任务（唯一部分索引）。

#### Scenario: 多 worker 并发领取
- **WHEN** 多个 worker 同时执行领取语句
- **THEN** 各自锁不同的行，不会领到同一个任务

#### Scenario: 重复入队被阻止
- **WHEN** 文档已有 queued 任务时再次入队
- **THEN** 被唯一部分索引拒绝

### Requirement: 僵死接管与心跳
worker SHALL 在处理过程中周期更新 `locked_at` 作为心跳；任务处于 running 且心跳超过 `INGEST__STALE_SECONDS`（默认 600）SHALL 视为 worker 崩溃、可被其他 worker 接管；被接管后原 worker 提交时 SHALL 因乐观锁而失败回滚。

#### Scenario: worker 崩溃后任务被接管
- **WHEN** worker 进程在处理中被强制结束
- **THEN** 心跳超时后任务被其他 worker 重新领取执行

### Requirement: 重试与死信
任务失败时若 `attempt < max_attempt`（默认 3），SHALL 延迟重投（`not_before = now() + 30s × 2^(attempt-1)`）；达到上限 SHALL 置为 failed 并记录 `last_error`，不再自动重试，但可通过接口查看原因并手动重放（`POST /jobs/{job_id}/retry`）。文档被删除时活动任务 SHALL 置为 cancelled，worker 在切换事务中 SHALL 再确认任务状态。

#### Scenario: 瞬时失败自动重试
- **WHEN** Embedding 接口超时导致任务失败且未达上限
- **THEN** 任务按指数退避延迟重投

#### Scenario: 达到上限进入死信
- **WHEN** 任务第 3 次失败
- **THEN** 状态 failed、记录 last_error，只能手动重试

### Requirement: worker 进程隔离与健壮性
worker SHALL 为独立进程（`python -m app.ingest.worker`），并发度 `INGEST__WORKER_CONCURRENCY`（默认 2）；收到 SIGTERM 后 SHALL 停止领取新任务并完成在途任务；单任务异常 SHALL NOT 使 worker 退出；解析等 CPU 密集操作 SHALL 放入线程池避免阻塞事件循环。

#### Scenario: 单任务崩溃不影响 worker
- **WHEN** 某任务抛出未预期异常
- **THEN** 异常被记录并走重试/置败流程，worker 继续处理下一个任务

### Requirement: 解析协议与解析器
解析 SHALL 实现统一 `DocumentParser` 协议，输出带页码注释（`<!-- page: N -->`）的 Markdown、标题、页数与 warnings：docling 负责 PDF/DOCX/PPTX/XLSX/HTML（含扫描件 OCR 与表格结构），纯文本/Markdown 直接读取；可选配置 `INGEST__PDF_PARSER=mineru` 走 MinerU API v4（未配置 token 时按永久性错误提示）。规范化 SHALL：剔除页眉页脚页码、合并连续空行、保留图题文字；正文有效字符少于 50 时任务失败并注明"未解析到有效正文"。

#### Scenario: 扫描件 OCR
- **WHEN** 入库图片型 PDF
- **THEN** OCR 产出可检索正文，低置信度页记入 warnings

#### Scenario: 纯图片 PDF 无正文
- **WHEN** 解析结果有效字符不足 50
- **THEN** 任务失败，原因为"未解析到有效正文"

#### Scenario: MinerU 未配置
- **WHEN** PDF 解析器配置为 mineru 但未填 token
- **THEN** 任务以永久性错误失败，提示配置或回退 docling

### Requirement: 按标题层级切分
切分 SHALL：在同级或更高级标题处断开小节并携带标题路径（heading_path）；正文不足 `CHUNKING__MIN_CHARS`（默认 120）的小节向后合并（末节向前合并）；节内按 `CHUNKING__MAX_CHARS`（默认 700）装块，尾块不足 MIN_CHARS 并入前块；超长块按类型拆分——表格按行拆并重复表头、代码按空行拆、普通文本用递归切分并保留 `CHUNKING__OVERLAP_CHARS`（默认 100）重叠；每块记录 seq、content_type、char_count、页码范围。

#### Scenario: 表格不拦腰截断丢表头
- **WHEN** 长表格被拆成多块
- **THEN** 每一片都重复表头行

#### Scenario: 短小节合并
- **WHEN** 末尾小节不足 120 字且无后继小节
- **THEN** 与前一小节合并，heading_path 取公共前缀，正文保留两个小标题行

### Requirement: 向量化输入带标题前缀
送入 Embedding 模型的文本 SHALL 为"标题路径 + 换行 + 正文"；`content` 存储干净正文；`content_hash` 对该拼接文本计算，作为向量复用依据。

#### Scenario: 短段落获得上下文
- **WHEN** 分块只有一句限额数字
- **THEN** 向量化输入包含其标题路径，向量语义完整

### Requirement: 分词器入库检索共用
分词 SHALL 由入库与检索共用同一份代码与词典（`app/rag/tokenizer.py`）：jieba 搜索模式切分、加载自定义词典（`app/rag/data/userdict.txt`）、过滤停用词、小写化；入库结果以空格连接写入 `search_text`，`tsv` 为 `to_tsvector('simple', search_text)` 存储生成列。

#### Scenario: 索引与查询口径一致
- **WHEN** 同一文本分别在入库与查询侧分词
- **THEN** 产出相同的词序列（同一函数）

#### Scenario: 专有名词不被切开
- **WHEN** 文本包含自定义词典收录的系统名
- **THEN** 该词作为整体进入分词结果

### Requirement: 向量化批处理与复用
Embedding SHALL 按批（`EMBEDDING__BATCH_SIZE` 默认 16）并发调用并以信号量限流，单批失败指数退避重试；重建文档时 SHALL 先读出当前版本分块的 content_hash→embedding 映射，内容未变的分块 SHALL NOT 重复调用 Embedding 接口。

#### Scenario: 改错别字重建
- **WHEN** 重新入库只改了一个错别字的文档
- **THEN** 仅为哈希变化的分块调用 Embedding

### Requirement: 版本化单事务切换
入库的最后一步 SHALL 在一个事务内完成：确认任务仍为 running（FOR UPDATE）→ 写入新版本分块 → 删除旧版本分块 → 文档置 ready 并以 `ingest_version` 乐观锁更新 → 任务置 succeeded。事务外任何失败 SHALL 不产生副作用（旧分块保持在线）；并发提交冲突时后提交者影响行数为 0 并回滚取消。

#### Scenario: 重建无空窗
- **WHEN** 重处理已在 ready 状态的文档
- **THEN** 读者在切换事务提交前后分别看到完整旧版本或完整新版本，不存在读不到分块的瞬间

#### Scenario: 切换失败回滚
- **WHEN** 写入新分块步骤出错
- **THEN** 整体回滚，旧分块仍在、文档保持原状态，任务按重试策略处理

### Requirement: 进度上报
worker SHALL 把进度写入 `ingest_jobs.progress`（`{"stage", "done", "total"}`），阶段依次为 parsing、chunking、embedding、indexing；`GET /api/v1/jobs/{job_id}` SHALL 对该文档可见的用户返回状态、进度与错误信息。

#### Scenario: 前端轮询进度
- **WHEN** 上传后轮询任务接口
- **THEN** 能看到当前阶段与已完成/总数，完成后状态为 succeeded
