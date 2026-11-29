"""权限谓词的唯一生成入口。所有能读到分块或文档内容的路径都必须使用它，不允许各处手写权限条件。"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, and_, false, or_, true

from app.db.models.chunk import Chunk
from app.db.models.document import Document
from app.db.models.enums import Visibility
from app.services.acl import AccessScope


@dataclass(frozen=True)
class AclColumns:
    """权限冗余列的集合。分块与文档的字段名不同（owner_id / uploaded_by），用列集抽象。"""

    space_id: Any
    visibility: Any
    department_ids: Any
    owner_id: Any
    clearance: Any


CHUNK_ACL = AclColumns(
    space_id=Chunk.space_id,
    visibility=Chunk.visibility,
    department_ids=Chunk.department_ids,
    owner_id=Chunk.owner_id,
    clearance=Chunk.clearance,
)

DOCUMENT_ACL = AclColumns(
    space_id=Document.space_id,
    visibility=Document.visibility,
    department_ids=Document.department_ids,
    owner_id=Document.uploaded_by,
    clearance=Document.clearance,
)


def build_acl_predicate(
    scope: AccessScope,
    space_ids: Iterable[uuid.UUID] | None = None,
    columns: AclColumns = CHUNK_ACL,
) -> ColumnElement[bool]:
    principal = scope.principal
    if principal.is_superuser:
        return true()

    # within=None 表示不限定空间（全库范围）；传入检索目标空间时只在这批空间里划分 owner/other
    within = list(space_ids) if space_ids is not None else None
    owner_spaces = scope.owner_space_ids(within)
    other_spaces = scope.other_space_ids(within)

    terms: list[ColumnElement[bool]] = []
    if owner_spaces:
        terms.append(columns.space_id.in_(owner_spaces))
    if other_spaces:
        visible = or_(
            columns.visibility == Visibility.PUBLIC,
            and_(
                columns.visibility == Visibility.DEPARTMENT,
                # "用户的部门在文档授权部门的子树里" 与
                # "文档授权部门在用户的祖先链上" 是同一件事，用数组重叠判断
                columns.department_ids.overlap(list(principal.dept_scope_ids)),
            ),
            and_(
                columns.visibility == Visibility.OWNER,
                columns.owner_id == principal.user_id,
            ),
        )
        terms.append(
            and_(
                columns.space_id.in_(other_spaces),
                visible,
                # 原生枚举按定义顺序比较：public < internal < confidential
                columns.clearance <= principal.max_clearance,
            )
        )
    # 没有任何可访问空间即拒绝：权限判断只有允许和拒绝两种结果
    if not terms:
        return false()
    return or_(*terms)
