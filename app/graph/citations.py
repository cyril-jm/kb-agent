"""引用解析：只保留正文实际引用的来源，去掉无效编号。"""

import re

from app.graph.state import Citation, SearchHit

CITATION_RE = re.compile(r"\[C(\d+)\]")


def extract_citations(answer: str, candidates: list[SearchHit]) -> tuple[str, list[Citation]]:
    """返回清理后的回答与引用列表。

    - 引用按首次出现的顺序排列并去重
    - 编号超出候选范围的标记（模型编出来的）从正文里删除
    - 检索到但没有被引用的分块不列入引用
    """
    by_index = {hit["index"]: hit for hit in candidates}
    seen: list[int] = []
    for match in CITATION_RE.finditer(answer):
        index = int(match.group(1))
        if index in by_index and index not in seen:
            seen.append(index)

    cleaned = CITATION_RE.sub(
        lambda m: m.group(0) if int(m.group(1)) in by_index else "",
        answer,
    )
    # 清理无效标记留下的多余空白与孤立标点
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([，。；、])", r"\1", cleaned).strip()

    citations: list[Citation] = [
        Citation(
            index=index,
            chunk_id=by_index[index]["chunk_id"],
            document_id=by_index[index]["document_id"],
            title=by_index[index]["title"],
            file_name=by_index[index]["file_name"],
            heading_path=by_index[index]["heading_path"],
            page_start=by_index[index]["page_start"],
            page_end=by_index[index]["page_end"],
        )
        for index in seen
    ]
    return cleaned, citations
