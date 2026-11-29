# 文档生命周期（document-management）

## Purpose

文档从上传到删除的完整管理：上传校验、审核流、归档/恢复/重处理/删除、权限变更同步、原文访问。入库管道的执行细节见 ingest-pipeline。

## Requirements

### Requirement: 上传校验顺序
`POST /api/v1/spaces/{space_id}/documents`（editor 及以上）SHALL 按序执行校验，任何一步不通过即拒绝且文件 SHALL NOT 落盘：① 大小——流式读取并计数，超过 `STORAGE__MAX_UPLOAD_MB`（默认 50）立即中止；② 类型——扩展名白名单与内容探测结果必须一致；③ 重复——同空间存在相同 sha256 且未归档的文档时返回 409 并附已有文档 id；④ 权限字段——`visibility` 必填且不设默认值，`visibility = department` 时 `department_ids` 至少一个，`clearance` 缺省为 internal。

#### Scenario: 超限中止不落盘
- **WHEN** 上传超过大小上限的文件
- **THEN** 请求中止（413），存储目录中没有该文件

#### Scenario: 扩展名伪装被拒
- **WHEN** 将 .exe 改名为 .pdf 上传
- **THEN** 扩展名与内容探测不一致，返回 415

#### Scenario: 重复上传
- **WHEN** 向同一空间上传 sha256 相同且未归档的文件
- **THEN** 返回 409 与已有文档 id

#### Scenario: visibility 缺失
- **WHEN** 上传请求未携带 visibility
- **THEN** 返回 422

### Requirement: 支持的格式与明确拒绝
系统 SHALL 支持 PDF / DOCX / PPTX / XLSX / HTML / Markdown / 纯文本；旧版 Office 二进制格式（.doc / .xls / .ppt）SHALL 返回 415 并提示另存为新格式。

#### Scenario: 旧格式上传
- **WHEN** 上传 .doc 文件
- **THEN** 返回 415，提示转换为新格式

### Requirement: 存储键不含用户输入
原始文件 SHALL 落盘到 `{RAW_DIR}/{yyyy}/{mm}/{uuid}{ext}`（按上传时间分桶），文件名 SHALL NOT 包含任何用户输入；哈希在上传流中增量计算。

#### Scenario: 中文文件名上传
- **WHEN** 上传文件名为任意语言的文件
- **THEN** 存储键为 uuid 命名，原始文件名只保存在 `file_name` 字段

### Requirement: 上传即入队
无需审核的空间，上传 SHALL 在同一事务写入 `documents`（状态 queued）与 `ingest_jobs`（状态 queued），返回 202 与文档、任务 id；前端凭任务 id 轮询进度。

#### Scenario: 上传成功响应
- **WHEN** 上传通过全部校验
- **THEN** 返回 202、文档 id 与任务 id，文档状态为 queued

### Requirement: 审核流
开启审核的空间 SHALL 支持 `submit`（提交审核）、`approve`（owner 通过并入队）、`reject`（owner 驳回，附理由，文档回到 pending）；审核通过与否 SHALL 留痕（reviewed_by / reviewed_at）。

#### Scenario: 驳回留痕
- **WHEN** owner 驳回待审文档
- **THEN** 文档回到 pending，驳回理由可查，reviewed_by 记录审核人

### Requirement: 生命周期操作
系统 SHALL 提供：归档（同一事务删除全部在线分块，状态 archived，原始文件保留）；恢复（状态置 queued 并创建任务，从原始文件重建）；重处理（创建新任务，不重复入队）；彻底删除（删除 documents 行，分块与任务级联删除，然后删除原始文件）。

#### Scenario: 归档后不可检索
- **WHEN** 文档被归档
- **THEN** 其分块全部删除，检索不再命中，原始文件仍在存储中

#### Scenario: 恢复重建
- **WHEN** 对归档文档执行 restore
- **THEN** 文档进入队列并从原始文件重建分块

#### Scenario: 重处理不重复入队
- **WHEN** 对已有 queued/running 任务的文档发起 reprocess
- **THEN** 返回 409（唯一部分索引保证同一文档同时只有一个活动任务）

### Requirement: 解析后上限
解析完成后页数超过 `INGEST__MAX_PAGES`（默认 500）或分块数超过 `INGEST__MAX_CHUNKS`（默认 3000）时，任务 SHALL 失败并提示拆分文档。

#### Scenario: 超页数文档
- **WHEN** 入库 600 页的 PDF
- **THEN** 任务失败，错误信息提示拆分文档

### Requirement: 权限变更同步分块
修改文档的可见性、密级、授权部门时，系统 SHALL 在同一事务更新 `documents` 与 `chunks` 的对应权限列并写审计日志，SHALL NOT 重算向量。

#### Scenario: 改可见性即时生效
- **WHEN** editor 将文档从公开改为部门可见
- **THEN** 该文档全部分块的 visibility 同步更新，下一次检索按新权限过滤，向量不变

### Requirement: 文档状态机
文档状态 SHALL 遵循：pending →（需审核）awaiting_review → queued → processing → ready /（未达重试上限回 queued / 达上限 failed）；failed 可手动重试回 queued；ready 可归档为 archived、可恢复重建。系统 SHALL 维持不变量：非 ready 状态下该文档没有在线分块；重处理期间旧版本分块保持在线，直到新版本在同一事务内替换。

#### Scenario: 重处理期间可检索
- **WHEN** ready 文档被重新处理
- **THEN** 处理期间另一连接仍能检索到旧分块，无空窗

#### Scenario: 状态与任务同步
- **WHEN** worker 每推进一次任务状态
- **THEN** documents.status 与 ingest_jobs.status 在同一事务内变更

### Requirement: 原始文件访问
`GET /api/v1/documents/{document_id}/file` SHALL 按文档可见性规则鉴权后返回原始文件，默认内联预览，`download=true` 时作为附件下载。

#### Scenario: 有权用户预览
- **WHEN** 按可见性规则有权查看该文档的用户请求 file 接口
- **THEN** 返回原始文件内容（inline）

#### Scenario: 无权用户
- **WHEN** 无权用户请求 file 接口
- **THEN** 返回与资源不存在相同的 404
