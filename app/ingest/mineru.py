"""MinerU 解析器（可选）：通过 MinerU API v4（mineru.net）网络解析，输出重建为带页码的 Markdown。

启用方式：INGEST__PDF_PARSER=mineru + MINERU__API_TOKEN；未配置 token 时 PDF 走 docling。
流程（官方 API v4）：
  1. POST /api/v4/file-urls/batch 申请上传链接（返回 batch_id 与上传 URL）
  2. PUT 文件到上传 URL（无需 Content-Type，服务端收完自动提交解析）
  3. 轮询 GET /api/v4/extract-results/batch/{batch_id}，直到 state=done/failed
  4. 下载 full_zip_url 并解压：full.md + *_content_list.json
content_list（含 page_idx 与标题层级）优先，用于重建带页码的 Markdown。
"""

import asyncio
import io
import json
import shutil
import time
import uuid
import zipfile
from pathlib import Path

import httpx
import structlog

from app.core.config import Settings
from app.ingest.errors import ParseError, PermanentIngestError
from app.ingest.parser import ParsedDocument, first_heading, normalize_markdown

logger = structlog.get_logger(__name__)

# 单个 API 请求的超时；轮询的整体截止时间由 settings.mineru.timeout_s 控制
_REQUEST_TIMEOUT = httpx.Timeout(30.0, read=60.0)
# state 的终态之外都是等待中：waiting-file / pending / running / converting
_DONE = "done"
_FAILED = "failed"


class MinerUParser:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._config = settings.mineru
        if client is None:
            client = httpx.AsyncClient(
                base_url=self._config.api_base_url,
                headers={"Authorization": f"Bearer {self._config.api_token}"},
                timeout=_REQUEST_TIMEOUT,
            )
        self._client = client

    async def parse(self, path: Path, mime_type: str) -> ParsedDocument:
        _ = mime_type
        if not self._config.api_token:
            raise PermanentIngestError(
                "MinerU 解析需要 MINERU__API_TOKEN（在 mineru.net/apiManage 创建），"
                "或把 INGEST__PDF_PARSER 改回 docling"
            )
        workdir = path.parent / f".mineru-{uuid.uuid4().hex[:8]}"
        try:
            zip_url = await self._submit_and_wait(path)
            await self._download_zip(zip_url, workdir)
            return self._collect(path, workdir)
        finally:
            # 解析产物已收集完毕，临时目录直接清理
            await asyncio.to_thread(shutil.rmtree, workdir, True)

    async def _submit_and_wait(self, path: Path) -> str:
        """申请上传链接、上传文件、轮询到终态，返回结果 zip 的下载地址。"""
        content = await asyncio.to_thread(path.read_bytes)
        batch_id, upload_url = await self._request_upload_url(path.name)
        await self._upload(upload_url, content)
        return await self._poll(batch_id)

    async def _request_upload_url(self, filename: str) -> tuple[str, str]:
        try:
            resp = await self._client.post(
                "/api/v4/file-urls/batch",
                json={
                    "model_version": self._config.model_version,
                    "enable_formula": True,
                    "enable_table": True,
                    "language": self._config.language,
                    "files": [{"name": filename, "data_id": uuid.uuid4().hex}],
                },
            )
            resp.raise_for_status()
            payload = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ParseError(f"MinerU 申请上传链接失败：{exc}") from exc
        if payload.get("code") != 0:
            raise ParseError(f"MinerU 申请上传链接被拒：{payload.get('msg')}")
        data = payload.get("data") or {}
        urls = data.get("file_urls") or []
        if not data.get("batch_id") or not urls:
            raise ParseError("MinerU 上传链接响应缺少 batch_id 或 file_urls")
        return str(data["batch_id"]), str(urls[0])

    async def _upload(self, upload_url: str, content: bytes) -> None:
        # 上传地址是对象存储的直传链接，不带 Authorization，也不用 Content-Type
        try:
            resp = await self._client.put(upload_url, content=content)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ParseError(f"MinerU 文件上传失败：{exc}") from exc

    async def _poll(self, batch_id: str) -> str:
        """轮询到终态；网络抖动时容忍重试，只有业务拒绝与超时才失败。"""
        deadline = time.monotonic() + self._config.timeout_s
        while True:
            if time.monotonic() > deadline:
                raise ParseError(f"MinerU 解析超时（>{self._config.timeout_s:.0f}s）")
            try:
                resp = await self._client.get(f"/api/v4/extract-results/batch/{batch_id}")
                resp.raise_for_status()
                payload = resp.json()
                if payload.get("code") != 0:
                    raise ParseError(f"MinerU 查询被拒：{payload.get('msg')}")
                results = (payload.get("data") or {}).get("extract_result") or []
                if not results:
                    raise ParseError("MinerU 结果响应缺少 extract_result")
            except ParseError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                # 单次查询失败（超时 / 连接重置 / JSON 残缺）不放弃整个任务
                logger.warning("mineru_poll_retry", error=str(exc))
                await asyncio.sleep(self._config.poll_interval_s)
                continue

            state = str(results[0].get("state", ""))
            if state == _DONE:
                zip_url = str(results[0].get("full_zip_url") or "")
                if not zip_url:
                    raise ParseError("MinerU 解析完成但缺少 full_zip_url")
                return zip_url
            if state == _FAILED:
                raise ParseError(f"MinerU 解析失败：{results[0].get('err_msg') or state}")
            await asyncio.sleep(self._config.poll_interval_s)

    async def _download_zip(self, zip_url: str, workdir: Path) -> None:
        try:
            resp = await self._client.get(zip_url)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise ParseError(f"MinerU 结果下载失败：{exc}") from exc

        def _unzip() -> None:
            with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
                archive.extractall(workdir)

        await asyncio.to_thread(_unzip)

    def _collect(self, source: Path, workdir: Path) -> ParsedDocument:
        markdown_files = [p for p in workdir.rglob("*.md") if p.stat().st_size > 0]
        if not markdown_files:
            raise ParseError("MinerU 未产出 Markdown 结果")
        # zip 里通常只有一份 full.md；有多份时取最大的正文
        md_path = max(markdown_files, key=lambda p: p.stat().st_size)
        markdown = md_path.read_text(encoding="utf-8", errors="replace")

        page_count = 1
        content_lists = sorted(workdir.rglob("*content_list.json"))
        if content_lists:
            try:
                items = json.loads(content_lists[0].read_text(encoding="utf-8"))
                rebuilt = markdown_from_content_list(items)
                if rebuilt.strip():
                    markdown = rebuilt
                pages = [
                    int(item["page_idx"]) + 1
                    for item in items
                    if isinstance(item.get("page_idx"), (int, float))
                ]
                if pages:
                    page_count = max(pages)
            except (json.JSONDecodeError, AttributeError, TypeError) as exc:
                # content_list 不可用时退回原始 Markdown，页码信息缺失
                logger.warning("mineru_content_list_unusable", error=str(exc))

        normalized = normalize_markdown(markdown)
        return ParsedDocument(
            markdown=normalized,
            title=first_heading(normalized) or source.stem,
            page_count=page_count,
        )


def markdown_from_content_list(items: list[dict[str, object]]) -> str:
    """把 content_list 的条目重建为带页码注释的 Markdown。

    条目形如 {"type": "text"/"table"/"image", "text": ..., "text_level": 1, "page_idx": 0}；
    字段在不同版本间有差异，缺失的字段一律安全跳过。
    """
    lines: list[str] = []
    current_page: int | None = None
    for item in items:
        raw_page = item.get("page_idx")
        page_idx = int(raw_page) if isinstance(raw_page, (int, float)) else None
        if page_idx is not None and page_idx != current_page:
            current_page = page_idx
            # page_idx 从 0 开始，页码注释从 1 开始
            lines.append(f"<!-- page: {page_idx + 1} -->")

        item_type = str(item.get("type", "text"))
        text = str(item.get("text", "") or "").strip()
        if item_type == "image":
            # 图片本体不处理，保留可能的图题文字
            if text:
                lines.append(f"（图：{text}）")
                lines.append("")
            continue
        if item_type == "table":
            table_body = item.get("table_body") or item.get("html") or text
            if table_body:
                lines.append(str(table_body))
                lines.append("")
            continue

        raw_level = item.get("text_level")
        if isinstance(raw_level, (int, float)):
            lines.append("#" * min(int(raw_level), 6) + " " + text)
        elif text:
            lines.append(text)
        lines.append("")
    return "\n".join(lines)
