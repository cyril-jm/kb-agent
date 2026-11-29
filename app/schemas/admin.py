"""管理员账号管理的请求与响应模型。"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.enums import Clearance


class AdminUserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=255)
    department_id: uuid.UUID | None = None
    # 账号角色固定两种：管理员（is_superuser）与普通成员；创建时分配
    is_superuser: bool = False
    max_clearance: Clearance = Clearance.INTERNAL


class AdminUserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=255)
    department_id: uuid.UUID | None = None
    is_superuser: bool | None = None
    is_active: bool | None = None
    max_clearance: Clearance | None = None
    # 置非空即为重置密码
    password: str | None = Field(default=None, min_length=8, max_length=128)


class AdminUserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    display_name: str
    email: str | None
    department_id: uuid.UUID | None
    department_name: str | None
    is_superuser: bool
    is_active: bool
    max_clearance: Clearance
    created_at: datetime


# ---- 部门管理 ----


class DepartmentCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=128)
    parent_id: uuid.UUID | None = None


class DepartmentUpdate(BaseModel):
    # name 与 parent_id 至少提供一个有效变更；parent_id 置空表示移到根部门
    name: str | None = Field(default=None, min_length=1, max_length=128)
    parent_id: uuid.UUID | None = None


class DepartmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    parent_id: uuid.UUID | None
    # 物化路径（祖先与自身 id 依次以 / 连接），管理端用于层级展示与子树过滤
    path: str
    created_at: datetime


# ---- 审计日志 ----


class AuditLogOut(BaseModel):
    id: int
    created_at: datetime
    actor_username: str | None
    action: str
    resource_type: str
    resource_id: str
    detail: dict[str, Any]
    ip: str | None
