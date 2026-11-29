"""索引侧与查询侧共用的中文分词。两边不一致会导致查不到，所以只保留这一份实现。"""

import re
from functools import lru_cache
from pathlib import Path

import jieba

# 字母、数字、下划线、中文、连字符
_TOKEN = re.compile(r"^[\w-]+$", re.UNICODE)
# 连续的 ASCII 词（含内部连字符与下划线）整体保留，如 OA、ERP-102、2024
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")

_DATA_DIR = Path(__file__).parent / "data"


@lru_cache(maxsize=1)
def _stopwords() -> frozenset[str]:
    path = _DATA_DIR / "stopwords.txt"
    if not path.exists():
        return frozenset()
    lines = path.read_text(encoding="utf-8").splitlines()
    return frozenset(line.strip() for line in lines if line.strip())


@lru_cache(maxsize=1)
def _ensure_initialized() -> None:
    # jieba.initialize() 会阻塞约一秒，只在首次调用时执行一次
    userdict = _DATA_DIR / "userdict.txt"
    if userdict.exists():
        jieba.load_userdict(str(userdict))
    jieba.initialize()


def tokenize(text: str) -> list[str]:
    _ensure_initialized()
    stopwords = _stopwords()
    tokens: list[str] = []
    # 先把 ASCII 词整体摘出来，jieba 会把 "ERP-102" 切成三段
    remainder_parts: list[str] = []
    last = 0
    for match in _ASCII_TOKEN_RE.finditer(text):
        remainder_parts.append(text[last : match.start()])
        tokens.append(match.group(0).lower())
        last = match.end()
    remainder_parts.append(text[last:])
    remainder = "".join(remainder_parts)
    # 搜索模式：长词再细切，召回更全
    for word in jieba.lcut_for_search(remainder):
        lowered = word.lower()
        if _TOKEN.match(lowered) and lowered not in stopwords:
            tokens.append(lowered)
    return tokens


def to_search_text(text: str) -> str:
    return " ".join(tokenize(text))
