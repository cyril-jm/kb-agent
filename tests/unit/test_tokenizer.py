"""分词器的单元测试：入库侧与查询侧必须一致。"""

from app.rag.tokenizer import to_search_text, tokenize


def test_chinese_words_segmented() -> None:
    tokens = tokenize("差旅费用超标时需要谁加签审批")
    assert "差旅" in tokens or "差旅费" in tokens
    assert "加签" in tokens  # 自定义词典收录


def test_lowercase_and_keep_identifiers() -> None:
    tokens = tokenize("OA 系统 ERP-102 2024")
    assert "oa" in tokens
    assert "erp-102" in tokens
    assert "2024" in tokens


def test_stopwords_removed() -> None:
    tokens = tokenize("报销 的 流程")
    assert "的" not in tokens
    assert "报销" in tokens


def test_index_and_query_share_same_function() -> None:
    # 索引侧与查询侧调用同一份代码（一致性由构造保证，这里固化契约）
    query_text = "住宿 标准 报销"
    assert to_search_text(query_text) == " ".join(tokenize(query_text))
