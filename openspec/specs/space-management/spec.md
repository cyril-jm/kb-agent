# 空间管理（space-management）

## Purpose

知识空间是权限与配置的基本单位：成员角色、公开性、审核开关、向量模型一致性约束，以及切分/检索参数的空间级覆盖。文档归属空间，检索按空间范围进行。

## Requirements

### Requirement: 创建空间
登录用户 SHALL 能通过 `POST /api/v1/spaces` 创建空间（`slug`、`name`、`is_public`、`requires_review`），创建者自动成为 owner；`slug` SHALL 全局唯一。

#### Scenario: 创建者获得 owner 角色
- **WHEN** 用户创建一个新空间
- **THEN** 该用户在 `space_members` 中获得 owner 角色

#### Scenario: slug 重复
- **WHEN** 使用已存在的 slug 创建空间
- **THEN** 返回 409

### Requirement: 成员角色能力矩阵
空间角色 SHALL 按 owner / editor / viewer 三级控制能力：owner 可管理成员、审核文档、修改空间配置并查看空间内全部文档；editor 可上传与编辑文档；viewer 只能检索与查看按可见性规则有权看到的内容。

#### Scenario: viewer 上传被拒
- **WHEN** viewer 请求上传文档接口
- **THEN** 返回 403

#### Scenario: editor 不能管理成员
- **WHEN** editor 请求添加成员接口
- **THEN** 返回 403

### Requirement: 公开空间可检索
`is_public = true` 的空间 SHALL 对所有登录用户开放检索与按可见性规则的读取（视同 viewer），SHALL NOT 开放上传与管理能力。

#### Scenario: 非成员检索公开空间
- **WHEN** 未加入任何空间关系的登录用户在公开空间中检索
- **THEN** 可命中该空间内其可见性条件允许的文档

### Requirement: 审核开关
`requires_review = true` 的空间，新上传文档 SHALL 进入 `awaiting_review` 且不入队，须 owner 审核通过（approve）后才开始入库；驳回（reject） SHALL 使文档回到待修改状态并记录理由。

#### Scenario: 开启审核的空间上传
- **WHEN** 向开启审核的空间上传文档
- **THEN** 文档状态为 awaiting_review，没有关联的入库任务

#### Scenario: 审核通过
- **WHEN** owner 对待审文档执行 approve
- **THEN** 文档进入入库队列

### Requirement: 向量模型一致性
空间 SHALL 在创建时固化 `embedding_model` 与 `embedding_dim`；入库与检索时系统 SHALL 校验当前配置与空间记录一致，不一致时任务失败并写明原因，SHALL NOT 将不同模型的向量混入同一空间。

#### Scenario: 更换全局 Embedding 模型后入库旧空间文档
- **WHEN** 全局 EMBEDDING__MODEL 改变后对既有空间执行入库
- **THEN** 任务失败，错误信息指明模型不一致

### Requirement: 空间级配置覆盖
空间 SHALL 支持以 `chunking_config`、`retrieval_config`（jsonb）覆盖全局切分与检索参数；未设置时使用全局配置。

#### Scenario: 空间自定义切分参数
- **WHEN** 空间设置了 chunking_config 后入库文档
- **THEN** 切分按空间配置执行

### Requirement: 成员管理与查找
owner SHALL 能添加、改角色、移除成员；owner 添加成员前 SHALL 能按用户名精确查找账号（`GET /spaces/{space_id}/user-lookup`）。系统 SHALL NOT 向普通成员提供用户枚举能力。

#### Scenario: owner 按用户名查找
- **WHEN** owner 以精确用户名调用 user-lookup
- **THEN** 返回该用户的 id 与显示名

#### Scenario: 普通成员尝试枚举
- **WHEN** 非 owner 请求成员添加前的用户查找
- **THEN** 返回 403

### Requirement: 删除空间级联
owner 删除空间 SHALL 级联删除其中的文档、分块与任务。

#### Scenario: 删除空间
- **WHEN** owner 删除空间
- **THEN** 该空间下文档、分块与入库任务一并删除，其原始文件按文档删除策略处理
