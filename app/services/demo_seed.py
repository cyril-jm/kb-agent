"""演示与测试共用的种子数据。所有账号初始密码相同，仅用于本地开发与测试。"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import hash_password
from app.db.models import Department, Space, SpaceMember, User
from app.db.models.enums import Clearance, SpaceRole

DEMO_PASSWORD = "kb-agent-demo"


async def seed_demo(session: AsyncSession, settings: Settings) -> dict[str, uuid.UUID]:
    """写入部门、用户、空间、成员。按 code/username/slug 判断已存在则跳过，可重复执行。

    返回的映射键形如 "dept:finance"、"user:alice"、"space:finance-internal"。
    """
    ids: dict[str, uuid.UUID] = {}
    await _seed_departments(session, ids)
    await _seed_users(session, ids)
    await _seed_spaces(session, settings, ids)
    return ids


async def _seed_departments(session: AsyncSession, ids: dict[str, uuid.UUID]) -> None:
    tree: list[tuple[str, str, str | None]] = [
        # (code, name, 父部门 code)
        ("company", "公司", None),
        ("rd-center", "研发中心", "company"),
        ("qa-team", "测试组", "rd-center"),
        ("finance", "财务部", "company"),
        ("marketing", "市场部", "company"),
        ("hr", "人力资源部", "company"),
    ]
    code_to_dept: dict[str, Department] = {}
    for code, name, parent_code in tree:
        existing = await session.execute(select(Department).where(Department.code == code))
        department = existing.scalar_one_or_none()
        if department is None:
            parent = code_to_dept.get(parent_code) if parent_code else None
            department = Department(
                code=code,
                name=name,
                parent_id=parent.id if parent else None,
                path=(parent.path if parent else "") + "/",  # 占位，flush 后写入真实 id
            )
            session.add(department)
            await session.flush()
            # 物化路径 = 祖先与自身 id 依次用 / 连接，如 /a1/b2/
            parent_path = parent.path if parent else "/"
            department.path = f"{parent_path}{department.id}/"
            session.add(department)
            await session.flush()
        code_to_dept[code] = department
        ids[f"dept:{code}"] = department.id


async def _seed_users(session: AsyncSession, ids: dict[str, uuid.UUID]) -> None:
    users: list[tuple[str, str, str | None, Clearance, bool]] = [
        # (username, display_name, 部门 code, 可读密级, 是否超管)
        ("admin", "管理员", None, Clearance.CONFIDENTIAL, True),
        ("alice", "艾丽丝", "finance", Clearance.CONFIDENTIAL, False),
        ("bob", "阿波", "rd-center", Clearance.INTERNAL, False),
        ("carol", "卡萝", "marketing", Clearance.INTERNAL, False),
        ("dave", "戴夫", "qa-team", Clearance.INTERNAL, False),
        ("eve", "伊芙", "finance", Clearance.INTERNAL, False),
    ]
    for username, display_name, dept_code, max_clearance, is_superuser in users:
        existing = await session.execute(select(User).where(User.username == username))
        user = existing.scalar_one_or_none()
        if user is None:
            user = User(
                username=username,
                hashed_password=hash_password(DEMO_PASSWORD),
                display_name=display_name,
                department_id=ids.get(f"dept:{dept_code}") if dept_code else None,
                max_clearance=max_clearance,
                is_superuser=is_superuser,
            )
            session.add(user)
            await session.flush()
        ids[f"user:{username}"] = user.id


async def _seed_spaces(
    session: AsyncSession, settings: Settings, ids: dict[str, uuid.UUID]
) -> None:
    spaces: list[tuple[str, str, str, bool, str, list[tuple[str, SpaceRole]]]] = [
        # (slug, name, description, 是否公开, owner 用户名, [(用户名, 角色)])
        ("company-policy", "公司制度", "全员可见的公司级制度", True, "admin", []),
        (
            "finance-internal",
            "财务部内部资料",
            "财务部内部文件",
            False,
            "alice",
            [("eve", SpaceRole.VIEWER)],
        ),
        (
            "rd-docs",
            "研发中心文档",
            "研发中心技术文档",
            False,
            "admin",
            [("bob", SpaceRole.EDITOR)],
        ),
    ]
    for slug, name, description, is_public, owner, members in spaces:
        existing = await session.execute(select(Space).where(Space.slug == slug))
        space = existing.scalar_one_or_none()
        if space is None:
            space = Space(
                slug=slug,
                name=name,
                description=description,
                is_public=is_public,
                requires_review=False,
                embedding_model=settings.embedding.model,
                embedding_dim=settings.embedding.dim,
                created_by=ids[f"user:{owner}"],
            )
            session.add(space)
            await session.flush()
            session.add(
                SpaceMember(space_id=space.id, user_id=ids[f"user:{owner}"], role=SpaceRole.OWNER)
            )
            for username, role in members:
                session.add(
                    SpaceMember(space_id=space.id, user_id=ids[f"user:{username}"], role=role)
                )
            await session.flush()
        ids[f"space:{slug}"] = space.id
