"""切分器的单元测试：小节合并、装块、拆长块、页码与标题路径。"""

from app.ingest.chunker import (
    chunk_markdown,
    content_hash_of,
    embed_text,
    merge_short_sections,
    split_into_sections,
)

SAMPLE = """# 差旅管理办法

差旅管理办法总则内容，适用范围是全体员工。为了规范差旅行为、控制费用支出、
保障员工出差期间的工作与生活需要，特制定本办法。本办法所称差旅，是指因公离开
常驻工作地开展的公务活动，包括市内以外的交通、住宿、餐饮等事项的开支与凭证
管理，各分支机构参照执行。

## 第三章 报销标准

### 3.1 住宿标准

一线城市每日不超过 600 元，二线城市每日不超过 400 元，且需要提供发票与入住水单，
超支部分需要事先报备并经过部门总监审批方可报销。同一城市连续住宿超过七个自然日时，
超出部分的费用标准下浮百分之二十，由财务部按月复核执行情况并对外通报。

### 3.2 餐补标准

早餐 30 元、午餐 50 元、晚餐 50 元。

### 3.3 交通费

市内交通实报实销。

## 第四章 审批流程

<!-- page: 5 -->

差旅申请需要提前两个工作日提交，由直属主管审批。

<!-- page: 6 -->

出差结束后五个工作日内提交报销单据。
"""


def test_sections_carry_heading_path() -> None:
    sections = split_into_sections(SAMPLE)
    paths = [s.heading_path for s in sections]
    assert paths[0] == ["差旅管理办法"]
    assert any(p == ["差旅管理办法", "第三章 报销标准", "3.1 住宿标准"] for p in paths)


def test_short_sections_merge_backward() -> None:
    sections = split_into_sections(SAMPLE)
    merged = merge_short_sections(sections, min_chars=120)
    # 3.2 与 3.3 都很短，应合并到同一节；标题路径取公共前缀
    target = next(s for s in merged if s.heading_path == ["差旅管理办法", "第三章 报销标准"])
    joined = "\n".join(b.text for b in target.blocks)
    assert "3.2 餐补标准" in joined
    assert "3.3 交通费" in joined


def test_pages_from_comments() -> None:
    drafts = chunk_markdown(SAMPLE, max_chars=700, min_chars=120, overlap_chars=100)
    page_chunks = [d for d in drafts if d.page_start is not None]
    assert page_chunks, "页码注释应被转换为 page_start"
    assert any(d.page_start == 5 for d in drafts)
    assert any(d.page_end == 6 for d in drafts)


def test_seq_sequential_from_one() -> None:
    drafts = chunk_markdown(SAMPLE)
    assert [d.seq for d in drafts] == list(range(1, len(drafts) + 1))


def test_long_text_splits_with_overlap() -> None:
    paragraph = "这是一段很长的正文。" * 120  # 约 1200 字
    markdown = f"# 长文\n\n{paragraph}"
    drafts = chunk_markdown(markdown, max_chars=700, min_chars=120, overlap_chars=100)
    assert len(drafts) >= 2
    assert all(d.char_count <= 820 for d in drafts), "允许略超上限但不能翻倍"
    assert all(d.heading_path == ["长文"] for d in drafts)


def test_table_not_split_midway_repeats_header() -> None:
    rows = "\n".join(f"| 项目{i} | 说明{i} |" for i in range(80))
    markdown = f"# 表格文档\n\n| 项目 | 说明 |\n|---|---|\n{rows}"
    drafts = chunk_markdown(markdown, max_chars=400, min_chars=120, overlap_chars=0)
    table_chunks = [d for d in drafts if d.content_type.value == "table"]
    assert len(table_chunks) >= 2
    for chunk in table_chunks:
        assert chunk.content.splitlines()[0] == "| 项目 | 说明 |"


def test_embed_text_has_heading_prefix() -> None:
    text = embed_text(["制度", "报销"], "正文内容")
    assert text == "制度 / 报销\n正文内容"
    assert len(content_hash_of(["制度", "报销"], "正文内容")) == 64
    # 相同内容哈希一致，是向量复用的依据
    assert content_hash_of(["制度", "报销"], "正文内容") == content_hash_of(
        ["制度", "报销"], "正文内容"
    )
    assert content_hash_of(["制度", "报销"], "正文内容") != content_hash_of(["其他"], "正文内容")


def test_content_before_heading_goes_to_virtual_section() -> None:
    markdown = "开头没有标题的正文。"
    sections = split_into_sections(markdown)
    assert sections[0].heading_path == []
