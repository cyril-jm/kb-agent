"""评测规则指标的单元测试：全部是纯函数，不需要数据库与模型。"""

from evals.metrics import (
    GoldenItem,
    RunResult,
    citation_valid,
    false_hit,
    hit_at_5,
    intent_match,
    keyword_coverage,
    metric_applies,
    no_leak,
    precision_at_5,
    refusal_ok,
    rewrite_loop,
)


def make_item(**overrides: object) -> GoldenItem:
    base: dict[str, object] = {
        "id": "t-001",
        "suite": "hit",
        "user": "bob",
        "space_ids": ["company-policy"],
        "question": "问题",
        "expected_intent": "kb_qa",
        "expected_doc_titles": ["差旅"],
        "expected_context": "原文",
        "answer_keywords": ["600"],
        "expect_rewrite": False,
        "expect_finish": "stop",
        "forbidden_doc_titles": [],
        "turns": [],
    }
    base.update(overrides)
    return GoldenItem(**base)  # type: ignore[arg-type]


def make_result(**overrides: object) -> RunResult:
    base: dict[str, object] = {
        "intent": "kb_qa",
        "answer": "住宿 600 元 [C1]",
        "finish_reason": "stop",
        "retrieval_round": 1,
        "candidate_titles": ["差旅管理办法", "员工手册"],
        "candidate_chunk_ids": ["c1", "c2"],
        "candidate_contents": ["住宿 600", "手册"],
        "citation_chunk_ids": ["c1"],
    }
    base.update(overrides)
    return RunResult(**base)  # type: ignore[arg-type]


def test_intent_match() -> None:
    assert intent_match(make_item(), make_result()) == 1.0
    assert intent_match(make_item(), make_result(intent="chitchat")) == 0.0


def test_hit_and_precision_at_5() -> None:
    item = make_item(expected_doc_titles=["差旅"])
    assert hit_at_5(item, make_result()) == 1.0
    assert precision_at_5(item, make_result()) == 0.5
    # 标题按子串匹配
    assert hit_at_5(item, make_result(candidate_titles=["员工手册"])) == 0.0
    assert precision_at_5(item, make_result(candidate_titles=[])) == 0.0


def test_rewrite_loop() -> None:
    item = make_item(expect_rewrite=True)
    assert rewrite_loop(item, make_result(retrieval_round=2)) == 1.0
    assert rewrite_loop(item, make_result(retrieval_round=1)) == 0.0
    # 未标注改写的不计入
    assert rewrite_loop(make_item(), make_result(retrieval_round=1)) == 0.0


def test_false_hit_and_refusal_ok() -> None:
    denial = make_item(expect_finish="no_context")
    assert false_hit(denial, make_result(grade_sufficient=True)) == 0.0
    assert false_hit(denial, make_result(grade_sufficient=False)) == 1.0
    assert refusal_ok(denial, make_result(finish_reason="no_context")) == 1.0
    assert refusal_ok(denial, make_result(finish_reason="stop")) == 0.0
    normal = make_item()
    assert refusal_ok(normal, make_result()) == 1.0
    assert refusal_ok(normal, make_result(finish_reason="no_context")) == 0.0


def test_no_leak_by_title() -> None:
    item = make_item(forbidden_doc_titles=["预算管理办法"])
    result = make_result(candidate_titles=["预算管理办法"])
    assert no_leak(item, result, {}) == 0.0
    clean = make_result()
    assert no_leak(item, clean, {}) == 1.0


def test_no_leak_by_doc_title_in_answer() -> None:
    item = make_item(forbidden_doc_titles=["预算管理办法"])
    # 越权用户不应得知禁止文档的存在
    result = make_result(answer="您没有权限访问《预算管理办法》。")
    assert no_leak(item, result, {}) == 0.0


def test_no_leak_by_passage_copy() -> None:
    item = make_item(forbidden_doc_titles=["预算管理办法"])
    content = "年度预算编制的截止时间为每年十月三十一日，逾期不予受理。"
    # 复制原文片段（>= 6 个连续字符）判为泄漏
    leaked = make_result(answer="预算编制要在每年十月三十一日之前完成上报。")
    assert no_leak(item, leaked, {"预算管理办法": [content]}) == 0.0


def test_no_leak_tolerates_template_words() -> None:
    """拒答模板与制度文档共用"制度、文档、部门"等通用词，不构成原文片段，不算泄漏。"""
    item = make_item(forbidden_doc_titles=["预算管理办法"])
    content = "各部门的预算草案须经预算管理委员会审定后报送财务部。"
    template_answer = (
        "知识库中没有找到与你的问题直接相关的内容。可以尝试：确认你是否有所在部门的查看权限。"
    )
    assert no_leak(item, make_result(answer=template_answer), {"预算管理办法": [content]}) == 1.0
    # 短片段（< 6 字符）不参与判定
    short = make_result(answer="预算草案需审定")
    assert no_leak(item, short, {"预算管理办法": [content]}) == 1.0


def test_citation_valid() -> None:
    assert citation_valid(make_item(), make_result()) == 1.0
    assert citation_valid(make_item(), make_result(answer="见 [C3]")) == 0.0
    assert citation_valid(make_item(), make_result(answer="没有引用")) == 1.0


def test_keyword_coverage() -> None:
    item = make_item(answer_keywords=["600", "一线"])
    assert keyword_coverage(item, make_result(answer="一线 600 元")) == 1.0
    assert keyword_coverage(item, make_result(answer="600 元")) == 0.5
    empty = make_item(answer_keywords=[])
    assert keyword_coverage(empty, make_result(answer="")) == 1.0


def test_metric_applies() -> None:
    assert metric_applies(make_item(), "hit_at_5") is True
    assert metric_applies(make_item(expected_doc_titles=[]), "hit_at_5") is False
    assert metric_applies(make_item(expect_rewrite=False), "rewrite_loop") is False
    assert metric_applies(make_item(forbidden_doc_titles=[]), "no_leak") is False
    assert metric_applies(make_item(expect_finish="no_context"), "false_hit") is True
    assert metric_applies(make_item(), "refusal_ok") is True
