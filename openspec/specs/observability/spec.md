# 可观测（observability）

## Purpose

Langfuse 自托管追踪与结构化日志：一轮问答一个 trace、命名与属性约定、隐私边界。目标是"每一轮都能回放"，且日志与追踪不含用户内容。

## Requirements

### Requirement: 一轮问答一个 trace
每轮问答 SHALL 产生一个名为 `chat_turn` 的 Langfuse trace：各节点为 span、模型调用为 generation、检索为 retriever 观测、融合与重排为显式 span；trace_id SHALL 由服务端生成并同时写入 `chat_turns.trace_id`，两边可互查。入库 SHALL 以 `@observe(name="ingest_document")` 一个任务一个 trace。

#### Scenario: 回放一轮问答
- **WHEN** 在 Langfuse 打开某轮的 trace
- **THEN** 可见各节点耗时、每次模型调用的输入输出与 token 用量、检索到的分块

#### Scenario: trace 与业务记录对齐
- **WHEN** 用 chat_turns.trace_id 在 Langfuse 检索
- **THEN** 找到同一轮的 trace

### Requirement: 属性与评分约定
追踪属性 SHALL 遵循：trace 名称 chat_turn / ingest_document；tags 按 chat / ingest / eval 区分来源；environment 取自配置；自定义属性以 `kb.` 为前缀（如 kb.prompt_version、kb.degraded）；轮开始时已知的属性放 metadata，轮结束才知的结果（intent、finish_reason、retrieval_rounds、user_feedback）SHALL 以评分形式记录；提示词 SHALL 带 PROMPT_VERSION 常量写入 trace。

#### Scenario: 按评分筛选坏例
- **WHEN** 在 Langfuse 中筛选 user_feedback = -1 的 trace
- **THEN** 列出全部被点踩的轮次

### Requirement: 隐私边界
追踪与日志 SHALL NOT 记录用户的问题内容与文档正文；上报的 user_id SHALL 使用内部 uuid 而非用户名；权限相关只记录可见范围本身（空间数量、角色、密级上限）。

#### Scenario: 日志检查
- **WHEN** 检索任一服务的日志输出
- **THEN** 不出现用户提问原文或分块正文

### Requirement: 未配置时静默禁用
未配置 Langfuse API Key 时 SDK SHALL 以空实现运行并打印告警，SHALL NOT 报错；单元测试与 CI SHALL 无 Langfuse 也能运行；进程退出前 SHALL 调用 shutdown 冲刷批量事件。

#### Scenario: 无 Key 运行测试
- **WHEN** 在没有 LANGFUSE__* 配置的环境跑测试
- **THEN** 全部通过，无追踪副作用

### Requirement: 结构化日志
日志 SHALL 使用 structlog 输出 JSON，字段固定（ts、level、event、request_id、trace_id 及按需的 user_id/session_id/turn_id/job_id、duration_ms）；事件名 SHALL 取自固定集合（ingest_job_started / ingest_job_finished / ingest_job_failed / retrieval_done / llm_call / acl_denied / degraded）；`degraded` SHALL 一律记 WARNING；排查质量问题去 Langfuse 看 trace，日志只负责定位故障。

#### Scenario: 降级可见
- **WHEN** 检索发生任何降级
- **THEN** 日志中出现 WARNING 级别的 degraded 事件
