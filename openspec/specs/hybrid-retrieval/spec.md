# 混合检索（hybrid-retrieval）

## Purpose

向量与关键词两路召回、RRF 融合、Rerank 重排与阈值截断、两级降级，以及权限谓词在检索前生效。检索入口 `HybridRetriever.search(queries, scope)` 为问答图与调试接口共用。

## Requirements

### Requirement: 权限预过滤语义
检索 SHALL 在召回前将 ACL 谓词作为 WHERE 条件作用于两路查询（先过滤后检索），低权限用户 SHALL 也能取满 k 条结果；此能力依赖 pgvector 迭代扫描（`hnsw.iterative_scan = relaxed_order`、`ef_search`、`max_scan_tuples`）。

#### Scenario: 低权限用户取满 k 条
- **WHEN** 可见分块占比较低的用户执行检索
- **THEN** 返回条数等于 k，且不含任何无权分块

#### Scenario: 过滤条件在扫描中逐行判断
- **WHEN** HNSW 索引扫描带权限条件执行
- **THEN** 结果不足时继续扫描直至取够 LIMIT 或达到 max_scan_tuples

### Requirement: 查询预处理与分词一致
查询侧 SHALL 使用与入库侧同一个分词器；关键词查询 SHALL 将分词结果以 ` or ` 连接交给 `websearch_to_tsquery('simple', …)` 解析（参数绑定，无 SQL 注入面）；无有效词时 SHALL 跳过关键词通道。

#### Scenario: 查询分词与索引一致
- **WHEN** 查询"费用 报销"相关文本
- **THEN** 分词结果与入库时对同一文本的切分一致，可命中索引

### Requirement: 向量通道
向量通道 SHALL 以余弦相似度（`1 - embedding <=> 查询向量`）在 ACL 过滤后的分块上取 Top-K（默认 `RETRIEVAL__VECTOR_K` = 30），迭代扫描结果 SHALL 在外层按相似度重排。

#### Scenario: 精确词靠关键词通道兜底
- **WHEN** 查询包含向量模型不敏感的文号、系统名
- **THEN** 关键词通道将其精确命中并进入融合

### Requirement: 关键词通道
关键词通道 SHALL 使用 `tsv` 上的 GIN 索引与 `ts_rank_cd`（归一化到 0-1）打分，OR 语义命中任一词即入候选。文档与接口命名 SHALL 称"关键词检索"而非 BM25（`ts_rank_cd` 缺少 IDF、词频饱和与长度归一化，靠评测量化影响，升级走 KeywordSearch 协议替换）。

#### Scenario: 多词任一命中
- **WHEN** 查询的多个词只有部分出现在文档中
- **THEN** 该文档仍进入候选（OR 而非 AND）

### Requirement: RRF 融合
融合 SHALL 使用 RRF：`score(d) = Σ w_i / (60 + rank_i(d))`，只使用排名不使用分数绝对值；向量与关键词默认权重各 1.0（关键词权重可配）；Agent 改写出多个查询时 SHALL 各跑一次两路召回并将全部排名列表一起融合，原问题对应查询权重 1.0、扩展查询默认 0.8。

#### Scenario: 两路都靠前得分最高
- **WHEN** 同一分块在两路中均排名靠前
- **THEN** 其融合分高于只在单路出现的分块

### Requirement: Rerank 重排与阈值截断
融合后 SHALL 取前 `RETRIEVAL__RERANK_CANDIDATES`（默认 20）条交给 Cross-Encoder 重排，剔除得分低于 `RETRIEVAL__RERANK_MIN_SCORE`（默认 0.3）的分块，取前 `RETRIEVAL__TOP_K`（默认 5）条进入模型上下文；Rerank 通过协议接入（provider：http / local / none）。

#### Scenario: 不相关候选被阈值剔除
- **WHEN** 候选的 Rerank 得分低于阈值
- **THEN** 该候选不进入上下文，宁可少给不给噪声

### Requirement: 两级降级
故障 SHALL 按下表降级且权限谓词照常生效，降级 SHALL 带标记（degraded）随结果与 SSE 事件输出：查询向量化失败→仅关键词（vector_unavailable）；查询无有效词或关键词通道出错→仅向量（keyword_skipped / keyword_unavailable）；Rerank 失败或超时→直接使用 RRF 排序且不做阈值截断（rerank_unavailable）；两路都失败→抛 RetrievalUnavailable 由 Agent 明确告知。

#### Scenario: Rerank 服务不可用
- **WHEN** Rerank 接口超时
- **THEN** 返回 RRF 排序结果并带 rerank_unavailable 标记，不做阈值截断

#### Scenario: 降级不放宽权限
- **WHEN** 任一降级路径执行
- **THEN** WHERE 条件仍来自同一个 ACL 谓词

### Requirement: 调试检索接口
`POST /api/v1/retrieval/search` SHALL 对 viewer 及以上角色开放，接受 `{space_ids, query, top_k?, with_rerank?, explain?}`，返回每条结果的各路排名、融合分、重排分、降级标记与各阶段耗时；`explain = true` SHALL 仅 owner 与超管可用，附执行计划。

#### Scenario: viewer 调试检索
- **WHEN** viewer 请求调试检索
- **THEN** 返回各路排名与分数

#### Scenario: explain 权限
- **WHEN** 非 owner 请求 explain = true
- **THEN** 返回 403
