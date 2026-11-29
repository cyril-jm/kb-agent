"""认证相关的请求与响应模型。"""

import uuid

from pydantic import BaseModel, ConfigDict

from app.db.models.enums import Clearance


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class DepartmentBrief(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class SpaceRoleBrief(BaseModel):
    space_id: uuid.UUID
    role: str


class CurrentUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    display_name: str
    department: DepartmentBrief | None
    max_clearance: Clearance
    is_superuser: bool
    space_roles: list[SpaceRoleBrief]
