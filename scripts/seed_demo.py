"""写入演示数据：部门、用户、空间、成员。

所有账号初始密码为 kb-agent-demo，仅限本地开发使用。

用法：uv run python -m scripts.seed_demo
"""

import asyncio

from app.core.config import get_settings
from app.db.session import create_engine, create_session_factory
from app.services.demo_seed import seed_demo


async def main() -> None:
    settings = get_settings()
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    async with factory() as session:
        ids = await seed_demo(session, settings)
        await session.commit()
    await engine.dispose()
    for key, value in ids.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    asyncio.run(main())
