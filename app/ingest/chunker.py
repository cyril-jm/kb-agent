"""按标题层级切分 Markdown。

输入是带页码注释的 Markdown，输出待入库的分块列表。
算法：切小节 → 合并短节 → 节内装块 → 拆长块 → 编号补元数据。
块内语义完整、不跨章节；边界落在自然语句上；表格和代码不拦腰截断。
"""

import hashlib
import re
from dataclasses import dataclass, field
from typing import Literal

from app.db.models.enums import ChunkType
from app.ingest.parser import PAGE_COMMENT_RE

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.、)])\s+")
_TABLE_SEP_RE = re.compile(r"^\|[\s:|-]+\|$")


@dataclass
class Block:
    kind: Literal["paragraph", "list", "table", "code"]
    text: str
    page: int | None = None


@dataclass
class Section:
    heading_path: list[str]
    heading_line: str | None  # 本节自己的标题行，合并时保留在正文里
    blocks: list[Block] = field(default_factory=list)


@dataclass
class ChunkDraft:
    content: str
    content_type: ChunkType
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    char_count: int
    seq: int = 0


def embed_text(heading_path: list[str], content: str) -> str:
    """送进 Embedding 模型的文本带标题前缀，给短段落补足上下文。"""
    prefix = " / ".join(heading_path)
    return f"{prefix}\n{content}" if prefix else content


def content_hash_of(heading_path: list[str], content: str) -> str:
    return hashlib.sha256(embed_text(heading_path, content).encode("utf-8")).hexdigest()


def chunk_markdown(
    markdown: str, *, max_chars: int = 700, min_chars: int = 120, overlap_chars: int = 100
) -> list[ChunkDraft]:
    sections = split_into_sections(markdown)
    sections = merge_short_sections(sections, min_chars)
    drafts: list[ChunkDraft] = []
    for section in sections:
        for group in build_section_chunks(section, max_chars, min_chars, overlap_chars):
            content = "\n".join(block.text for block in group)
            pages = [block.page for block in group if block.page is not None]
            drafts.append(
                ChunkDraft(
                    content=content,
                    content_type=dominant_type(group),
                    heading_path=section.heading_path,
                    page_start=min(pages) if pages else None,
                    page_end=max(pages) if pages else None,
                    char_count=len(content),
                    seq=len(drafts) + 1,
                )
            )
    return drafts


def split_into_sections(markdown: str) -> list[Section]:
    sections: list[Section] = []
    current: Section | None = None
    current_emitted = True
    stack: list[tuple[int, str]] = []  # (级别, 标题文本)
    page: int | None = None
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        page_match = PAGE_COMMENT_RE.match(stripped)
        if page_match:
            page = int(page_match.group(1))
            i += 1
            continue

        heading_match = _HEADING_RE.match(stripped)
        if heading_match:
            level = len(heading_match.group(1))
            text = heading_match.group(2).strip()
            # 在同级或更高级标题处断开
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
            # 只有真正产生正文的标题才生成小节；紧跟下一级标题的"容器标题"
            # 不产生空节，标题路径由后续小节继承
            current = Section(heading_path=[t for _, t in stack], heading_line=stripped)
            current_emitted = False
            i += 1
            continue

        if stripped.startswith("```"):
            code_lines = [line]
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < len(lines):
                code_lines.append(lines[i])
                i += 1
            current, current_emitted = _append_block(
                current, sections, Block("code", "\n".join(code_lines), page), current_emitted
            )
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            table_lines = [line]
            i += 1
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i])
                i += 1
            current, current_emitted = _append_block(
                current, sections, Block("table", "\n".join(table_lines), page), current_emitted
            )
            continue

        if _LIST_RE.match(line):
            current, current_emitted = _append_block(
                current, sections, Block("list", stripped, page), current_emitted
            )
            i += 1
            continue

        if stripped:
            current, current_emitted = _append_block(
                current, sections, Block("paragraph", stripped, page), current_emitted
            )
        i += 1
    return sections


def _append_block(
    current: Section | None, sections: list[Section], block: Block, emitted: bool
) -> tuple[Section, bool]:
    if current is None:
        # 标题之前的正文放进一个无标题的虚拟小节
        current = Section(heading_path=[], heading_line=None)
        sections.append(current)
        emitted = True
    elif not emitted:
        sections.append(current)
        emitted = True
    current.blocks.append(block)
    return current, emitted


def merge_short_sections(sections: list[Section], min_chars: int) -> list[Section]:
    merged: list[Section] = []
    pending: list[Section] = []
    pending_parent: list[str] | None = None
    for section in sections:
        parent = section.heading_path[:-1]
        if pending and parent != pending_parent:
            # 与待合并节不同父标题（不同分支）的小节不能互相合并，先落盘
            merged.append(_combine(pending))
            pending = []
            pending_parent = None
        if not pending:
            pending_parent = parent
        pending.append(section)
        if _body_chars(pending) >= min_chars:
            merged.append(_combine(pending))
            pending = []
            pending_parent = None
    if pending:
        # 最后一节向前合并：尾部的短节们合成一节
        merged.append(_combine(pending))
    return merged


def build_section_chunks(
    section: Section, max_chars: int, min_chars: int, overlap_chars: int
) -> list[list[Block]]:
    groups: list[list[Block]] = []
    buf: list[Block] = []
    buf_len = 0
    for block in section.blocks:
        block_len = len(block.text) + 1
        if block_len > max_chars:
            # 拆长块
            if buf:
                groups.append(buf)
                buf, buf_len = [], 0
            groups.extend([piece] for piece in split_long_block(block, max_chars, overlap_chars))
            continue
        if buf_len + block_len > max_chars:
            groups.append(buf)
            buf, buf_len = [], 0
        buf.append(block)
        buf_len += block_len
    if buf:
        if buf_len < min_chars and groups:
            # 尾块并入前一块，允许略超上限
            groups[-1].extend(buf)
        else:
            groups.append(buf)
    return groups


def split_long_block(block: Block, max_chars: int, overlap_chars: int) -> list[Block]:
    if block.kind == "table":
        return _split_table(block, max_chars)
    if block.kind == "code":
        return _pack_blocks(block, re.split(r"\n\s*\n", block.text), max_chars)
    return _split_text(block, max_chars, overlap_chars)


def _split_table(block: Block, max_chars: int) -> list[Block]:
    """表格按行拆，每一片里重复表头。"""
    lines = block.text.splitlines()
    header: list[str] = []
    body = lines
    if len(lines) >= 2 and _TABLE_SEP_RE.match(lines[1]):
        header = [lines[0], lines[1]]
        body = lines[2:]
    pieces: list[str] = []
    current = list(header)
    current_len = sum(len(x) + 1 for x in current)
    for row in body:
        if current and current_len + len(row) + 1 > max_chars:
            pieces.append("\n".join(current))
            current = list(header)
            current_len = sum(len(x) + 1 for x in current)
        current.append(row)
        current_len += len(row) + 1
    if current:
        pieces.append("\n".join(current))
    return [Block("table", piece, block.page) for piece in pieces]


def _pack_blocks(block: Block, parts: list[str], max_chars: int) -> list[Block]:
    pieces: list[str] = []
    current: list[str] = []
    current_len = 0
    for part in parts:
        if current and current_len + len(part) + 1 > max_chars:
            pieces.append("\n\n".join(current))
            current, current_len = [], 0
        current.append(part)
        current_len += len(part) + 2
    if current:
        pieces.append("\n\n".join(current))
    return [Block(block.kind, piece, block.page) for piece in pieces]


def _split_text(block: Block, max_chars: int, overlap_chars: int) -> list[Block]:
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=max_chars,
        chunk_overlap=overlap_chars,
        separators=["\n\n", "\n", "。", "！", "？", "；", "，", ""],
        length_function=len,
    )
    pieces = [piece for piece in splitter.split_text(block.text) if piece.strip()]
    return [Block(block.kind, piece, block.page) for piece in pieces]


def dominant_type(blocks: list[Block]) -> ChunkType:
    chars: dict[str, int] = {}
    for block in blocks:
        chars[block.kind] = chars.get(block.kind, 0) + len(block.text)
    for kind, chunk_type in (("table", ChunkType.TABLE), ("code", ChunkType.CODE)):
        if chars.get(kind, 0) > 0:
            return chunk_type
    if chars.get("list", 0) >= chars.get("paragraph", 0):
        return ChunkType.LIST
    return ChunkType.TEXT


def _body_chars(sections: list[Section]) -> int:
    return sum(len(block.text) for section in sections for block in section.blocks)


def _combine(sections: list[Section]) -> Section:
    if len(sections) == 1:
        return sections[0]
    prefix = _common_prefix([s.heading_path for s in sections])
    blocks: list[Block] = []
    for section in sections:
        own_headings = section.heading_path[len(prefix) :]
        # 标题行不在公共前缀里的，保留在正文里
        if own_headings and section.heading_line:
            blocks.append(Block("paragraph", section.heading_line))
        blocks.extend(section.blocks)
    return Section(heading_path=prefix, heading_line=None, blocks=blocks)


def _common_prefix(paths: list[list[str]]) -> list[str]:
    if not paths:
        return []
    prefix = list(paths[0])
    for path in paths[1:]:
        k = 0
        while k < min(len(prefix), len(path)) and prefix[k] == path[k]:
            k += 1
        prefix = prefix[:k]
    return prefix
