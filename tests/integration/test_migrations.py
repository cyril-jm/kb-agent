"""迁移链路集成测试：upgrade / downgrade 全程可执行。"""

import os

import pytest
from alembic.config import Config

from alembic import command
from app.core.config import get_settings

pytestmark = pytest.mark.integration


def test_migration_upgrade_downgrade_cycle(pg_url: str) -> None:
    os.environ["DATABASE__URL"] = pg_url
    get_settings.cache_clear()
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0001")
    command.upgrade(cfg, "head")
