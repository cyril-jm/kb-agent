# API 约定（api-conventions）

## Purpose

全部 REST 接口的公共约定：路径与编码、错误体格式、请求关联、分页、探针与生产环境开关。各能力的具体端点见对应 spec。

## Requirements

### Requirement: 统一前缀与编码
接口 SHALL 统一挂在 `/api/v1` 前缀下，请求与响应为 JSON（文件上传除外），编码 UTF-8，时间 SHALL 为 ISO 8601 的 UTC 表示（带 Z）。参数校验失败 SHALL 返回 422，`detail` 为逐字段错误列表。

#### Scenario: 时间字段格式
- **WHEN** 任一接口返回时间字段
- **THEN** 格式为 ISO 8601 UTC

### Requirement: 错误体格式
业务错误 SHALL 返回统一结构 `{"error": {"code", "message", "request_id"}}`，错误码 SHALL 取自固定集合（BAD_REQUEST / UNAUTHORIZED / FORBIDDEN / NOT_FOUND / CONFLICT / PAYLOAD_TOO_LARGE / UNSUPPORTED_MEDIA_TYPE / VALIDATION_ERROR / RATE_LIMITED / INTERNAL / SERVICE_UNAVAILABLE）。

#### Scenario: 角色不足
- **WHEN** viewer 调用需要 editor 的接口
- **THEN** 返回 403 与 code = FORBIDDEN 的错误体

### Requirement: 请求关联
每个响应 SHALL 带 `X-Request-Id` 头；错误体中的 request_id SHALL 与日志及追踪的 metadata 一致，可按一次请求将三者对齐。

#### Scenario: 按请求 id 排查
- **WHEN** 拿到错误响应中的 request_id
- **THEN** 能在日志与 Langfuse 中定位同一次请求

### Requirement: 游标分页
列表接口 SHALL 使用游标分页：请求带 `limit` 与 `cursor`，响应为 `{"items": [...], "next_cursor": "…"}`，`next_cursor` 为空表示没有下一页。

#### Scenario: 翻页
- **WHEN** 携带上一次响应的 next_cursor 请求列表
- **THEN** 返回下一页且不含已读条目

### Requirement: 健康与就绪探针
`GET /healthz` SHALL 公开返回存活状态；`GET /readyz` SHALL 检查数据库连通与检查点表存在后返回就绪状态，SHALL NOT 依赖外部模型服务，避免启动被外部依赖卡住。

#### Scenario: 数据库不可用
- **WHEN** 数据库连接失败时请求 readyz
- **THEN** 返回非就绪状态

#### Scenario: 模型服务不可用不影响就绪
- **WHEN** LLM/Embedding 服务不可达但数据库正常
- **THEN** readyz 仍返回就绪

### Requirement: 生产环境关闭接口文档
交互式文档（/docs）与 OpenAPI 描述 SHALL 受 `APP__DOCS_ENABLED` 控制，生产环境 SHALL 关闭。

#### Scenario: 生产访问 /docs
- **WHEN** APP__DOCS_ENABLED = false 时访问 /docs
- **THEN** 不可访问
