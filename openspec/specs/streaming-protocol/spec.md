# 流式协议（streaming-protocol）

## Purpose

问答的 SSE 事件协议：传输格式、事件类型与顺序、token 过滤与客户端约定。事件由问答图的流式适配层（custom / messages / updates 三种流模式）转换产生。

## Requirements

### Requirement: 传输格式
问答接口 SHALL 通过 POST 返回 `text/event-stream`，事件为 `event` + JSON `data`；每个事件 SHALL 带自增 id（为断点续传预留，首版不实现续传）；服务端 SHALL 提供空闲心跳并设置禁止缓存与禁止代理缓冲的响应头；`done` 或 `error` SHALL 为最后一个事件，随后关闭连接。

#### Scenario: 一条流以终止事件结束
- **WHEN** 一轮问答正常完成或出错
- **THEN** 流以 done 或 error 结束，服务端关闭连接

### Requirement: 事件类型与顺序
一轮 kb_qa 问答 SHALL 依序产生：`meta`（turn_id/session_id/trace_id）→ `status`(analyze) → `analysis`（intent、standalone_question）→ `status`(retrieve) → `retrieval`（round、hits、degraded）→ `grade`（sufficient、reason）→［不足时 `rewrite` → 第二轮 status/retrieval/grade］→ `status`(generate) → `token`*（正文增量）→ `done`；chitchat SHALL 不产生 analysis 之外的检索类事件。`retrieval` 事件的 Hit SHALL 只含元数据（index、chunk_id、document_id、title、file_name、heading_path、页码、rerank_score），SHALL NOT 含正文。

#### Scenario: 改写重检的事件序列
- **WHEN** 第一轮评估不足并改写重检
- **THEN** 事件序列包含 grade(false)、rewrite 与第二轮的 status/retrieval/grade

#### Scenario: Hit 不携带正文
- **WHEN** 客户端收到 retrieval 事件
- **THEN** 每条 hit 只有定位与展示字段，无正文内容

### Requirement: token 过滤
`messages` 流模式下 SHALL 仅转发生成类节点（generate、small_talk）的正文 token，SHALL NOT 转发结构化输出节点与思考过程（reasoning）内容；no_context 的固定文案 SHALL 由节点经流写入器以 token 事件推送，客户端渲染方式与正常回答一致。

#### Scenario: reasoning 不下发
- **WHEN** 模型返回带思考过程的输出
- **THEN** 客户端只收到 generate/small_talk 节点的正文 token

### Requirement: done 载荷
`done` 事件 SHALL 携带 turn_id、finish_reason、完整 answer（含引用标记）、citations（与 Hit 字段一致、去掉 rerank_score）、token 用量、first_token_ms、latency_ms、rounds。

#### Scenario: 客户端定稿
- **WHEN** 收到 done 事件
- **THEN** 可据 answer 渲染最终回答、据 citations 建立角标到来源的映射

### Requirement: 客户端断开不自动重发
客户端 SHALL NOT 在网络中断后自动重发同一请求（重发会产生新一轮）；重新生成 SHALL 由用户显式触发。

#### Scenario: 中断后行为
- **WHEN** SSE 连接中断
- **THEN** 客户端不自动重发，服务端将该轮记为 cancelled
