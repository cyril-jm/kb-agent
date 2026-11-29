# 认证（auth）

## Purpose

用户身份认证与凭据管理：密码登录、JWT 签发与校验、当前用户信息查询、管理员账号管理入口的权限门槛。角色与可见范围的推导见 access-control；管理员账号与部门管理见 admin-console。

## Requirements

### Requirement: 密码登录
系统 SHALL 提供 `POST /api/v1/auth/login`，接受 OAuth2 密码表单（`username`、`password`），校验通过后返回 `access_token`、`token_type` 与 `expires_in`。

#### Scenario: 登录成功
- **WHEN** 提交的用户名存在、账号未停用且密码正确
- **THEN** 返回有效的 access_token

#### Scenario: 失败原因不区分
- **WHEN** 用户名不存在或密码错误
- **THEN** 返回相同的失败响应，不区分"用户不存在"与"密码错误"

#### Scenario: 停用账号拒绝登录
- **WHEN** 用户 `is_active = false`
- **THEN** 拒绝登录

### Requirement: JWT 载荷最小化
系统 SHALL 使用 HS256 签发 JWT，载荷只包含用户 id（`sub`）与过期时间（`exp`），有效期为 `APP__ACCESS_TOKEN_EXPIRE_MINUTES`（默认 120）。

#### Scenario: 令牌不含权限信息
- **WHEN** 解码任意已签发的 access_token
- **THEN** 载荷中不包含角色、部门、密级等权限字段，权限信息在每次请求时从数据库重新加载

#### Scenario: 过期令牌
- **WHEN** 携带已过期令牌调用受保护接口
- **THEN** 返回 401

### Requirement: 密码哈希
系统 SHALL 使用 Argon2id 存储用户密码，任何接口不得返回密码哈希。

#### Scenario: 密码不可逆读取
- **WHEN** 通过用户管理接口查看账号
- **THEN** 响应中不包含 `hashed_password`

### Requirement: 当前用户信息
系统 SHALL 提供 `GET /api/v1/auth/me`，返回当前用户的部门、可读密级上限（`max_clearance`）及其在各空间的角色。

#### Scenario: 携带有效令牌查询
- **WHEN** 已登录用户请求该接口
- **THEN** 返回其所在部门、可读密级上限与空间角色映射
