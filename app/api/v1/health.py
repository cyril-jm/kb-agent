"""存活与就绪探针。readyz 只检查数据库连通，不检查外部模型服务。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ServiceUnavailableError
from app.db.session import get_session

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, str]:
    try:
        await session.execute(text("SELECT 1"))
        # 检查点表由 AsyncPostgresSaver.setup() 创建，属于就绪条件
        row = await session.execute(text("SELECT to_regclass('public.checkpoints')"))
        if row.scalar() is None:
            raise ServiceUnavailableError("检查点表未初始化")
    except ServiceUnavailableError:
        raise
    except Exception:
        raise ServiceUnavailableError("数据库不可用") from None
    return {"status": "ready"}
