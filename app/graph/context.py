"""上下文拼装与历史窗口。"""

from collections.abc import Sequence

from app.graph.state import SearchHit


def build_context_block(candidates: list[SearchHit], max_chars: int) -> str:
    """每个候选一个编号；超出预算时从排名靠后的分块开始丢弃。"""
    blocks: list[str] = []
    total = 0
    for hit in candidates:
        location = " › ".join(hit["heading_path"]) or hit["title"]
        page = f"（第 {hit['page_start']} 页）" if hit["page_start"] else ""
        block = f"[C{hit['index']}] 来源：《{hit['title']}》 › {location}{page}\n{hit['content']}"
        if total + len(block) > max_chars and blocks:
            break
        blocks.append(block)
        total += len(block) + 2
    return "\n\n".join(blocks)


def history_window(messages: Sequence[object], max_messages: int) -> list[object]:
    """只取最近 N 条历史；不含本轮刚追加的问题（由调用方保证）。

    max_messages <= 0 表示关闭历史窗口；注意切片 -0 等于 0，必须显式返回空列表。
    """
    if max_messages <= 0:
        return []
    return list(messages[-max_messages:])
