# 管理端（admin-console）

## Purpose

超级管理员的后台能力：账号增删改查、部门树管理与审计日志查询。接口行为以本规范与根目录 README 的「API 与 SSE 协议」一节为准。

## Requirements

### Requirement: 管理端访问门槛
`/api/v1/admin/*` 下的全部接口 SHALL 仅对 `is_superuser = true` 的用户开放，其余用户一律 403。账号角色固定为两种：管理员（is_superuser）与普通成员，创建时分配。

#### Scenario: 普通成员访问管理端
- **WHEN** 非管理员请求任意 /admin 接口
- **THEN** 返回 403

### Requirement: 账号管理
管理员 SHALL 能列出、创建、更新与删除账号（`GET/POST/PATCH/DELETE /api/v1/admin/users`），创建时指定用户名、初始密码与显示名（可选邮箱、所属部门、管理员角色与可读密级上限），更新可修改显示名、邮箱、部门、可读密级上限、停用状态或重置密码。列表按创建时间排序并含部门名。

#### Scenario: 创建账号
- **WHEN** 管理员创建账号
- **THEN** 密码以 Argon2id 哈希保存，响应不包含密码哈希，账号可登录

#### Scenario: 用户名或邮箱重复
- **WHEN** 创建或更新时用户名/邮箱与既有账号冲突
- **THEN** 返回 409

#### Scenario: 停用账号
- **WHEN** 管理员将账号置为停用
- **THEN** 该账号无法登录（见 auth），其在公开空间的可见性随之失效

### Requirement: 部门管理
管理员 SHALL 能列出、创建、重命名、移动与删除部门（`GET/POST/PATCH/DELETE /api/v1/admin/departments`）。创建时指定 code（小写字母、数字、下划线或连字符）、名称与可选父部门；部门以物化路径（`path`，祖先与自身 id 依次以 `/` 连接）维护层级，创建时按父链自动生成。更新支持重命名与跨父移动（二者至少提供一个，`parent_id` 置空表示移到根）：移动 SHALL 将自身与全部后代部门的 path 前缀整体重写为以新父链为根的新路径，子树的父子关系与部门 code 保持不变；SHALL NOT 将部门移动到自身或自身的任何后代之下（环路防护，返回 409），目标父部门不存在时返回 404。删除 SHALL 在仍有账号归属或存在下级部门时返回 409。增删改与移动 SHALL 写审计日志，移动动作为 `department.move` 且含移动前后的父部门。

#### Scenario: 创建下级部门
- **WHEN** 管理员在某部门下创建子部门
- **THEN** 子部门 path 为父 path 加自身 id

#### Scenario: 跨父移动子树路径级联
- **WHEN** 管理员将一个带后代的部门移动到新父部门下
- **THEN** 该部门及其全部后代的 path 均以新父链开头，code 与子树内部父子关系不变

#### Scenario: 移动到自身后代被拒绝
- **WHEN** 管理员将部门移动到自身的某个后代部门之下
- **THEN** 返回 409，部门树与 path 不发生任何变化

#### Scenario: 移回根
- **WHEN** 管理员将某部门的 parent_id 置空
- **THEN** 该部门成为根部门，其子树 path 以自身 id 为根并级联更新

#### Scenario: 删除被阻止
- **WHEN** 管理员删除仍有账号归属或存在下级部门的部门
- **THEN** 返回 409 并提示先调整归属或处理下级部门

### Requirement: 审计日志查询
管理员 SHALL 能查询审计日志（`GET /api/v1/admin/audit-logs`），按时间倒序返回，`limit` 默认 100、上限 500；每条含操作人用户名、动作、资源类型与 id、变更明细与 IP。

#### Scenario: 查询最近操作
- **WHEN** 管理员查询审计日志
- **THEN** 返回按时间倒序的操作记录，含权限变更前后值与操作人用户名

### Requirement: 账号管理审计
账号创建、更新与删除 SHALL 写审计日志（动作 `user.create` / `user.update` / `user.delete`），记录操作者与来源 IP。更新 SHALL 在变更明细中记录所改字段的 before/after，其中权限相关字段（管理员角色、停用状态、可读密级上限、所属部门）MUST 完整留痕；重置密码 SHALL 只记录"发生过重置"的标记，口令明文与哈希 SHALL NOT 写入日志。

#### Scenario: 创建账号留痕
- **WHEN** 管理员创建账号
- **THEN** 审计日志新增一条 user.create，含用户名、管理员角色与密级上限初值

#### Scenario: 权限变更记前后值
- **WHEN** 管理员将某账号提升为管理员
- **THEN** 该条审计的变更明细包含 is_superuser 的 before/after

#### Scenario: 重置密码不泄口令
- **WHEN** 管理员重置某账号密码
- **THEN** 该条审计只含重置标记，不含任何口令内容

#### Scenario: 删除账号留痕
- **WHEN** 管理员删除某账号
- **THEN** 审计日志新增一条 user.delete，含被删账号的用户名
