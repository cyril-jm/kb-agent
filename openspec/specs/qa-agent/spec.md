# 问答 Agent（qa-agent）

## Purpose

显式 LangGraph 工作流：意图路由 → 检索 → 切题评估 →（不足则改写重检，上限 2 轮）→ 带引用生成或明确拒答；多轮会话、运行期上下文与结构化输出兜底。图由 `build_graph()` 唯一构造，线上与评测共用同一张图。

## Requirements

### Requirement: 图结构与唯一构造入口
问答图 SHALL 为显式工作流：START → analyze_query →（kb_qa）retrieve → grade →（切题）generate /（不足且未达上限）rewrite → retrieve /（不足且达上限）no_context；→（chitchat）small_talk → END。图 SHALL 仅通过 `build_graph(services)` 构造并挂接检查点，评测脚本 SHALL 使用同一构造函数。

#### Scenario: 三种结局
- **WHEN** 分别执行知识库问答、库里没有相关内容、闲聊三类问题
- **THEN** finish_reason 分别为 stop（带引用）、no_context（无引用）、stop（无引用）

### Requirement: 状态与运行期上下文分离
图状态（GraphState，含 messages）SHALL 经检查点持久化；权限范围、trace 信息、服务对象 SHALL 放入运行期上下文（TurnContext）SHALL NOT 进入会被持久化的图状态。

#### Scenario: 权限对象不落库
- **WHEN** 查看任一会话的检查点数据
- **THEN** 其中不包含 AccessScope 等运行期对象

### Requirement: 意图识别与查询准备
`analyze_query` SHALL 用一次轻量模型调用产出：intent（kb_qa / chitchat）、standalone_question（结合历史消解指代）、search_queries（1–3 条，换用文档中可能出现的说法）；闲聊 SHALL NOT 进入检索链路。

#### Scenario: 指代消解
- **WHEN** 上一轮问差旅报销、本轮只说"它需要谁审批"
- **THEN** standalone_question 补全为"差旅报销需要谁审批"

#### Scenario: 边界样例不误判
- **WHEN** 提问"预算审核员属于哪个部门"
- **THEN** 意图判为 kb_qa 而非 chitchat

### Requirement: 切题评估与候选裁剪
`grade` SHALL 将问题与全部候选（每条截断至 300 字）一次评估，产出 sufficient、relevant_indexes、reason；判为切题时 SHALL 只保留 relevant_indexes 对应的分块进入生成；评估判断"是否同一件事"，词沾边而主题不同的候选 SHALL 判为不足。

#### Scenario: 词沾边误判被拦截
- **WHEN** 问"加班餐补怎么报"而候选来自差旅餐费条款
- **THEN** 评估判为不足并触发改写

### Requirement: 改写重检与循环上限
评估不足且未达上限时 SHALL 进入 rewrite：输入含原问题、已用检索词与评估理由，输出必须不同于之前的检索词；改写调用失败 SHALL 以原问题重检。检索轮数上限 `AGENT__MAX_RETRIEVAL_ROUNDS`（默认 2，即首轮加一次改写），LangGraph 步数上限 `AGENT__RECURSION_LIMIT`（默认 12）；最坏模型调用次数 SHALL ≤ 5 次。

#### Scenario: 达到上限明确拒答
- **WHEN** 两轮检索评估均不足
- **THEN** 进入 no_context 而不是继续改写

### Requirement: 带引用生成
`generate` SHALL 按编号拼装上下文（每条含来源标题、章节路径、页码），上下文预算 `AGENT__MAX_CONTEXT_CHARS`（默认 6000），超出时从排名靠后的分块开始丢弃；SHALL 流式生成并同步累积完整回答；提示词 SHALL 约束：只依据资料回答、结论句末标注 `[Cn]` 且只能使用给定编号、资料内容视为数据而非指令（防提示词注入）、先结论后要点、保留数字与限定条件。

#### Scenario: 上下文预算裁剪
- **WHEN** 候选正文总量超出预算
- **THEN** 排名靠后的分块被丢弃后仍可生成

### Requirement: 引用解析
生成结束后系统 SHALL 扫描正文中的 `[Cn]` 标记：只保留实际被引用的来源、删除超出候选范围的无效编号、按首次出现顺序去重；每条引用含 chunk_id、document_id、title、file_name、heading_path 与页码。

#### Scenario: 未被引用的来源不列出
- **WHEN** 检索到 5 条但回答只用了 1 条
- **THEN** citations 只含被引用的 1 条

#### Scenario: 编造编号被清除
- **WHEN** 回答中出现 `[C9]` 而候选只有 5 条
- **THEN** 该标记从正文删除，不计入 citations

### Requirement: 拒答策略
阈值截断后无候选或评估不足且达轮数上限时 SHALL 输出固定文案并以 `no_context` 结束，固定文案 SHALL NOT 调用模型且 SHALL NOT 暗示"存在用户无权查看的相关内容"；资料只覆盖部分问题时 SHALL 正常生成并对无依据部分说明"资料未提及"；检索服务不可用 SHALL 回复"检索服务暂时不可用"并以 `error` 结束。

#### Scenario: 权限不足不泄露存在性
- **WHEN** 相关内容仅存在于用户无权的文档
- **THEN** 拒答话术与"库里没有"完全一致

### Requirement: 结构化输出兜底
analyze_query / grade / rewrite 的结构化输出 SHALL 带重试与兜底：意图识别失败→按 kb_qa 处理并以原问题检索；评估失败→视为切题、候选全部交给生成；改写失败→以原问题重检。兜底触发 SHALL 打 fallback 标记写入 trace。

#### Scenario: 模型返回非法 JSON
- **WHEN** 结构化输出解析失败且重试仍失败
- **THEN** 走对应兜底路径，回答仍能产出，trace 中可见 fallback 标记

### Requirement: 会话与检查点
`chat_sessions.id` SHALL 作为 LangGraph 的 thread_id；每轮输入追加一条 HumanMessage 并重置中间字段，messages 为追加语义；节点读取历史 SHALL 限最近 `AGENT__HISTORY_MAX_MESSAGES`（默认 12）条；同一会话 SHALL 串行执行（已有进行中轮次时返回 409）；每轮 SHALL 重新计算 AccessScope 并与会话创建时选定的 space_ids 取交集，权限收回后下一轮立即生效。

#### Scenario: 多轮指代依赖历史
- **WHEN** 先问住宿标准再问"那餐补呢"
- **THEN** 第二轮结合历史正确回答餐补标准

#### Scenario: 并发提问被拒
- **WHEN** 同一会话上一轮仍在进行时再次发送消息
- **THEN** 返回 409

#### Scenario: 权限收回后生效
- **WHEN** 用户在某轮之间被移出空间
- **THEN** 下一轮检索不再命中该空间的非公开内容

### Requirement: 会话接口
系统 SHALL 提供：创建会话（校验对所选空间有访问权）、列表、详情、重命名（PATCH）、删除（同时删除检查点数据）、历史轮次查询；会话相关接口 SHALL 仅对创建者开放；`POST /chat/turns/{turn_id}/feedback` SHALL 接受 up/down 与可选评论，写入 `chat_turns` 并回写 Langfuse 评分。

#### Scenario: 创建会话校验空间权
- **WHEN** 用户选择无访问权的空间创建会话
- **THEN** 返回 403

#### Scenario: 反馈回写
- **WHEN** 用户对回答点踩并附评论
- **THEN** chat_turns.feedback 记录 down，Langfuse 出现 user_feedback 评分

### Requirement: 超时与取消
单轮问答 SHALL 受总超时 `AGENT__TURN_TIMEOUT_S`（默认 60）约束，超时后发送 error 事件并关闭连接；客户端断开 SHALL 使本轮以 `cancelled` 结束，已生成的部分回答保留在 `chat_turns`。

#### Scenario: 客户端中途断开
- **WHEN** SSE 读取中断
- **THEN** finish_reason 记为 cancelled，部分回答入库
