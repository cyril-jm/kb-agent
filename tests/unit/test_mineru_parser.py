"""MinerU 解析器的单元测试：API 全流程（MockTransport）、content_list 重建、路由开关。"""

import asyncio
import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from app.core.config import MinerUSettings, Settings
from app.ingest.errors import ParseError, PermanentIngestError
from app.ingest.mineru import MinerUParser, markdown_from_content_list
from app.ingest.parser import RouterParser

ITEMS = [
    {"type": "text", "text": "差旅管理办法", "text_level": 1, "page_idx": 0},
    {"type": "text", "text": "住宿标准", "text_level": 2, "page_idx": 0},
    {"type": "text", "text": "一线城市每日不超过 600 元。", "page_idx": 0},
    {"type": "image", "text": "费用示意图", "page_idx": 1},
    {"type": "table", "table_body": "<table><tr><td>城市</td></tr></table>", "page_idx": 1},
]


def test_content_list_rebuild_with_page_comments() -> None:
    markdown = markdown_from_content_list(ITEMS)
    assert "<!-- page: 1 -->" in markdown
    assert "<!-- page: 2 -->" in markdown
    assert "# 差旅管理办法" in markdown
    assert "## 住宿标准" in markdown
    assert markdown.index("# 差旅管理办法") < markdown.index("<!-- page: 2 -->")
    assert "（图：费用示意图）" in markdown
    assert "<table>" in markdown


def test_content_list_missing_fields_are_skipped() -> None:
    markdown = markdown_from_content_list([{"type": "text", "text": "只有正文"}])
    assert markdown.strip() == "只有正文"
    # 空 items 不应报错
    assert markdown_from_content_list([]).strip() == ""


def test_collect_prefers_content_list(tmp_path: Path) -> None:
    """zip 解压后的目录里 full.md 与 *_content_list.json 并存时，content_list 优先。"""
    workdir = tmp_path / "extracted"
    workdir.mkdir()
    (workdir / "full.md").write_text("# 原始 Markdown", encoding="utf-8")
    (workdir / "doc_content_list.json").write_text(json.dumps(ITEMS), encoding="utf-8")
    (tmp_path / "sample.pdf").touch()

    parser = _parser()
    parsed = parser._collect(tmp_path / "sample.pdf", workdir)
    # content_list 的页码信息应该生效
    assert parsed.page_count == 2
    assert parsed.title == "差旅管理办法"
    assert "住宿标准" in parsed.markdown


def test_collect_falls_back_to_markdown(tmp_path: Path) -> None:
    workdir = tmp_path / "extracted"
    workdir.mkdir()
    (workdir / "full.md").write_text("# 只有正文没有列表", encoding="utf-8")
    source = tmp_path / "doc.pdf"
    source.touch()

    parser = _parser()
    parsed = parser._collect(source, workdir)
    assert parsed.page_count == 1
    assert parsed.title == "只有正文没有列表"


def _parser(
    handler: Callable[[httpx.Request], httpx.Response] | None = None, **overrides: object
) -> MinerUParser:
    config = MinerUSettings(api_token="test-token", poll_interval_s=0.0, **overrides)  # type: ignore[arg-type]
    settings = Settings(mineru=config)
    client = None
    if handler is not None:
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url=config.api_base_url,
            headers={"Authorization": f"Bearer {config.api_token}"},
        )
    return MinerUParser(settings, client=client)


def _result_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("full.md", "# 差旅管理办法\n\n一线城市每日不超过 600 元。")
        archive.writestr("doc_content_list.json", json.dumps(ITEMS))
    return buffer.getvalue()


def test_parse_full_api_flow(tmp_path: Path) -> None:
    """上传链接 → PUT 上传 → 轮询 done → 下载 zip → content_list 重建。"""
    source = tmp_path / "policy.pdf"
    source.write_bytes(b"%PDF-1.4 fake content")
    seen: list[httpx.Request] = []
    states = iter(["pending", "running", "done"])

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/api/v4/file-urls/batch":
            assert request.headers["authorization"] == "Bearer test-token"
            body = json.loads(request.content)
            assert body["model_version"] == "vlm"
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "batch_id": "batch-1",
                        "file_urls": ["http://storage.example.com/upload"],
                    },
                },
            )
        if request.url.host == "storage.example.com":
            # 上传直传链接：PUT 文件字节
            assert request.method == "PUT"
            assert request.content == b"%PDF-1.4 fake content"
            return httpx.Response(200)
        if request.url.path == "/api/v4/extract-results/batch/batch-1":
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "extract_result": [
                            {"state": next(states), "full_zip_url": "http://cdn.example.com/r.zip"}
                        ]
                    },
                },
            )
        if request.url.host == "cdn.example.com":
            return httpx.Response(200, content=_result_zip())
        return httpx.Response(404)

    parser = _parser(handler)
    parsed = asyncio.run(parser.parse(source, "application/pdf"))
    assert parsed.page_count == 2
    assert parsed.title == "差旅管理办法"
    assert "<!-- page: 2 -->" in parsed.markdown
    # 轮询到 done 之前一直查询
    assert sum(1 for r in seen if "extract-results" in str(r.url)) == 3


def test_parse_fails_when_state_failed(tmp_path: Path) -> None:
    source = tmp_path / "bad.pdf"
    source.write_bytes(b"pdf")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v4/file-urls/batch":
            return httpx.Response(
                200,
                json={"code": 0, "data": {"batch_id": "b", "file_urls": ["http://s/up"]}},
            )
        if request.method == "PUT":
            return httpx.Response(200)
        if "extract-results" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {"extract_result": [{"state": "failed", "err_msg": "页数超限"}]},
                },
            )
        return httpx.Response(404)

    parser = _parser(handler)
    with pytest.raises(ParseError, match="页数超限"):
        asyncio.run(parser.parse(source, "application/pdf"))


def test_parse_requires_token(tmp_path: Path) -> None:
    source = tmp_path / "a.pdf"
    source.write_bytes(b"pdf")
    config = MinerUSettings(api_token="")
    parser = MinerUParser(Settings(mineru=config))
    with pytest.raises(PermanentIngestError, match="MINERU__API_TOKEN"):
        asyncio.run(parser.parse(source, "application/pdf"))


def test_parse_rejects_api_error_code(tmp_path: Path) -> None:
    source = tmp_path / "a.pdf"
    source.write_bytes(b"pdf")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": -60018, "msg": "今日额度已用完"})

    parser = _parser(handler)
    with pytest.raises(ParseError, match="额度"):
        asyncio.run(parser.parse(source, "application/pdf"))


def test_router_uses_mineru_for_pdf_when_configured(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.ingest.parser import ParsedDocument

    settings = Settings()
    settings.ingest.pdf_parser = "mineru"
    router = RouterParser(settings)

    async def fake_parse(self: MinerUParser, path: Path, mime_type: str) -> ParsedDocument:
        return ParsedDocument(markdown="fake", title="fake", page_count=1)

    monkeypatch.setattr(MinerUParser, "parse", fake_parse)
    result = asyncio.run(router.parse(tmp_path / "a.pdf", "application/pdf"))
    assert result.markdown == "fake"
