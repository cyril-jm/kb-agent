"""提示词加载。每个提示词一个文件，版本号常量写入 trace 的 metadata。"""

from functools import lru_cache
from pathlib import Path

# 提示词改动会改变评测结果，改提示词前后的评测结果才可以比较
PROMPT_VERSION = "1"

_PROMPTS_DIR = Path(__file__).parent / "prompts"


@lru_cache(maxsize=16)
def load_prompt(name: str) -> str:
    return (_PROMPTS_DIR / f"{name}.txt").read_text(encoding="utf-8")
