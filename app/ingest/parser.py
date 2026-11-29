"""文档解析：统一输出带页码注释的 Markdown。

页码注释形如 <!-- page: 12 -->，切分器读取它填 page_start / page_end，
引用才能跳回原文。docling 不在模块顶部导入，避免拖慢与解析无关的进程。
"""

import asyncio
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.ingest.mineru import MinerUParser

PAGE_COMMENT_RE = re.compile(r"<!-- page: (\d+) -->")

TEXT_MIME_TYPES = frozenset({"text/markdown", "text/plain"})


@dataclass(frozen=True)
class ParsedDocument:
    markdown: str
    title: str | None
    page_count: int
    warnings: list[str] = field(default_factory=list)


class DocumentParser(Protocol):
    async def parse(self, path: Path, mime_type: str) -> ParsedDocument: ...


class RouterParser:
    """按 MIME 类型与配置分发：Markdown / 纯文本直接读取；PDF 可选 MinerU；
    其余交给 docling。"""

    def __init__(self, settings: "Settings | None" = None) -> None:
        if settings is None:
            from app.core.config import get_settings

            settings = get_settings()
        self._settings = settings
        self._text = TextParser()
        self._docling: DoclingParser | None = None
        self._mineru: MinerUParser | None = None

    async def parse(self, path: Path, mime_type: str) -> ParsedDocument:
        if mime_type in TEXT_MIME_TYPES:
            return await self._text.parse(path, mime_type)
        if mime_type == "application/pdf" and self._settings.ingest.pdf_parser == "mineru":
            if self._mineru is None:
                from app.ingest.mineru import MinerUParser

                self._mineru = MinerUParser(self._settings)
            return await self._mineru.parse(path, mime_type)
        if self._docling is None:
            self._docling = DoclingParser()
        return await self._docling.parse(path, mime_type)


class TextParser:
    async def parse(self, path: Path, mime_type: str) -> ParsedDocument:
        raw = await asyncio.to_thread(path.read_bytes)
        text = raw.decode("utf-8", errors="replace")
        normalized = normalize_markdown(text)
        return ParsedDocument(
            markdown=normalized,
            title=first_heading(normalized),
            page_count=1,
        )


class DoclingParser:
    """PDF / DOCX / PPTX / XLSX / HTML。转换器在进程内只建一次，模型只加载一次。"""

    def __init__(self) -> None:
        self._converter: Any = build_converter()

    async def parse(self, path: Path, mime_type: str) -> ParsedDocument:
        result = await asyncio.to_thread(self._converter.convert, str(path))
        doc = result.document
        markdown_lines: list[str] = []
        warnings: list[str] = []
        current_page: int | None = None
        title: str | None = None

        for item, level in _iter_items(doc):
            page_no = _item_page(item)
            if page_no is not None and page_no != current_page:
                current_page = page_no
                markdown_lines.append(f"<!-- page: {page_no} -->")
            line = _item_markdown(item, doc, level)
            if line is None:
                continue
            if title is None and _is_title(item):
                title = str(getattr(item, "text", "")).strip() or None
            markdown_lines.append(line)

        try:
            pages = doc.pages()
            page_count = len(pages)
        except Exception:
            page_count = max(current_page or 1, 1)
        return ParsedDocument(
            markdown=normalize_markdown("\n".join(markdown_lines)),
            title=title,
            page_count=page_count,
            warnings=warnings,
        )


def build_converter() -> Any:
    # docling 导入开销大，放在函数内惰性加载
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions()
    options.do_ocr = True
    options.do_table_structure = True
    # 类名与属性以 2.153 版核实，属性挂载方式以官方文档为准
    options.table_structure_options.mode = TableFormerMode.ACCURATE  # type: ignore[attr-defined]
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )


def _iter_items(doc: object) -> list[tuple[object, int]]:
    """兼容不同 docling-core 版本的遍历接口。"""
    try:
        return [(item, 0) for item in doc.iterate_items()]  # type: ignore[attr-defined]
    except Exception:
        return []


def _item_page(item: object) -> int | None:
    prov = getattr(item, "prov", None)
    if prov:
        page_no = getattr(prov[0], "page_no", None)
        if page_no is not None:
            return int(page_no)
    return None


def _is_title(item: object) -> bool:
    return type(item).__name__ in ("TitleItem", "DocItemTitle", "Title")


def _item_markdown(item: object, doc: object, level: int) -> str | None:
    name = type(item).__name__
    text = str(getattr(item, "text", "") or "").strip()
    if name in ("TitleItem", "DocItemTitle", "Title"):
        return f"# {text}" if text else None
    if name in ("SectionHeaderItem", "DocItemSectionHeader", "SectionHeader"):
        header_level = int(getattr(item, "level", 1) or 1)
        return f"{'#' * min(header_level + 1, 6)} {text}" if text else None
    if name in ("ListItem", "DocItemListItem", "ListItemChild"):
        return f"- {text}" if text else None
    if "Table" in name:
        exporter = getattr(item, "export_to_markdown", None)
        if exporter is not None:
            try:
                exported = exporter(doc=doc)
            except TypeError:
                exported = exporter()
            if exported:
                return str(exported)
        return None
    if "Picture" in name:
        # 图片本体首版不处理，保留图题文字
        caption = _picture_caption(item, doc)
        return caption or None
    return text or None


def _picture_caption(item: object, doc: object) -> str:
    getter = getattr(item, "caption_text", None)
    if getter is not None:
        try:
            caption = getter(doc=doc)
        except TypeError:
            caption = getter()
        if caption:
            return f"（图：{str(caption).strip()}）"
    return "（图）"


def normalize_markdown(text: str) -> str:
    """合并连续空行、去掉行尾空白、统一全角空格。"""
    text = text.replace("　", " ")
    merged: list[str] = []
    blank = False
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line:
            if blank:
                continue
            blank = True
        else:
            blank = False
        merged.append(line)
    return "\n".join(merged).strip()


def first_heading(markdown: str) -> str | None:
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("# ") and stripped[2:].strip():
            return stripped[2:].strip()
    return None
