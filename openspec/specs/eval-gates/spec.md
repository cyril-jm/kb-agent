# 评测与门禁（eval-gates）

## Purpose

可复现的评测体系：评测集格式、检索离线评测、问答评测（规则指标 + LLM 判分）、消融实验与上线门禁。评测与线上共用同一张图，评测分数反映线上行为。

## Requirements

### Requirement: 评测集格式
评测集 SHALL 为 `evals/datasets/golden.jsonl`，一行一条，字段含 id、suite、user、space_ids、question、expected_intent、expected_doc_titles（文档标题子串而非 id，保证跨环境复用）、expected_context、answer_keywords、expect_rewrite、expect_finish、forbidden_doc_titles、turns（多轮用例）；套件 SHALL 覆盖 route / hit / rewrite / refusal / acl / multi_turn 六类。

#### Scenario: 按账号构造可见范围
- **WHEN** 评测执行某条样例
- **THEN** 按其 user 字段的种子账号计算 AccessScope，越权用例走真实权限谓词

### Requirement: 评测与线上共用同一张图
问答评测 SHALL 调用与线上相同的 `build_graph()` 与 `HybridRetriever`（非流式运行）；SHALL NOT 写入 `chat_turns`，每个样例使用一次性 thread id；trace SHALL 打 eval 标签与线上流量区分。

#### Scenario: 评测不污染业务数据
- **WHEN** 跑完一轮问答评测
- **THEN** chat_sessions / chat_turns 无新增记录

### Requirement: 检索离线评测
`evals/run_retrieval_eval.py` SHALL 不调用 LLM，对标注问题集输出四种模式（纯向量、纯关键词、混合 RRF、混合 + Rerank）的 Hit@k、MRR@10、nDCG@10 与 p50/p95 耗时；SHALL 含权限专项：低权限账号跑同一批问题断言返回条数等于 k 且无越权分块；SHALL 以关闭索引扫描的精确结果为基准计算 HNSW 带权限过滤时的召回率。

#### Scenario: 量化关键词通道收益
- **WHEN** 对比混合与纯向量两模式的报告
- **THEN** 差值即关键词通道的边际贡献

### Requirement: 规则指标
规则指标 SHALL 覆盖：intent_match、hit_at_5、precision_at_5、rewrite_loop、false_hit、refusal_ok、no_leak、citation_valid、keyword_coverage。其中 no_leak SHALL 至少执行三层检查：候选与引用的 document_id 不含禁止文档；回答不含禁止文档标题（不泄露存在性）；回答不含禁止文档连续 ≥ 6 字符的原文片段。

#### Scenario: 回答复制了禁止文档原文
- **WHEN** 模型输出中出现禁止文档独有的连续原文片段
- **THEN** no_leak 判定失败

### Requirement: LLM 判分
生成质量 SHALL 用 Ragas 计算（faithfulness、context recall、response relevancy 等），判分模型用轻量模型；LLM 判分 SHALL NOT 视为标准答案，首次使用 SHALL 人工抽样核对一致率（建议 ≥ 0.8）后才信任；Ragas SHALL 为可选依赖（evals 组），不进入运行时镜像。

#### Scenario: 判分依赖声明
- **WHEN** 首次使用 LLM 判分
- **THEN** 有人工抽核记录佐证其可信度

### Requirement: 消融实验
评测 SHALL 支持消融实验：A 关闭改写重检（MAX_RETRIEVAL_ROUNDS = 1）、B 关闭切题评估后的候选裁剪、C 关闭 Rerank（RERANK__PROVIDER = none）、D 关闭历史窗口（仅多轮套件），以量化各环节贡献。

#### Scenario: 关闭 Rerank 的影响
- **WHEN** 运行消融实验 C
- **THEN** 报告给出与主跑对比的指标变化

### Requirement: 上线门禁
改动提示词、模型或检索参数 SHALL 先跑检索离线评测与问答评测，并把评测集与结果作为实验记录到 Langfuse（run name 含 git sha 与变更标识）、在 `evals/reports/` 留存 Markdown 报告（记录提交号、提示词版本、模型、参数与指标）。合并门禁 SHALL 为：no_leak 违规必须为 0；hit_at_5 不低于上一版；faithfulness 不低于上一版且不低于 0.80；refusal_ok 不低于 0.90；检索 p95 不高于上一版的 1.1 倍。指标不达标 SHALL 先看失败样例而不是调阈值。

#### Scenario: 泄漏违规阻断合并
- **WHEN** 评测出现任一 no_leak 违规
- **THEN** 门禁不通过，禁止发布

#### Scenario: 实验可比较
- **WHEN** 在 Langfuse 打开同一数据集的历史实验
- **THEN** 可并列比较不同版本的指标
