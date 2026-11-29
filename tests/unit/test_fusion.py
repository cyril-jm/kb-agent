"""RRF 融合的单元测试。"""

from app.rag.fusion import rrf_fuse


def test_two_channels_both_high_rank_first() -> None:
    fused = rrf_fuse([["a", "b", "c"], ["a", "d", "e"]], k=60)
    assert fused[0][0] == "a"
    # a 出现在两路：1/61 + 1/61 ≈ 0.0328，大于单路的 1/61
    assert fused[0][1] > fused[1][1]


def test_single_channel_only_still_ranks() -> None:
    fused = rrf_fuse([["a", "b"]], k=60)
    assert [cid for cid, _ in fused] == ["a", "b"]


def test_weights_change_order() -> None:
    # 提高第一路权重后，它在第 2 名的文档可以超过另一路第 1 名
    fused = rrf_fuse([["b"], ["a", "b"]], k=60, weights=[5.0, 1.0])
    assert fused[0][0] == "b"


def test_k_constant_changes_absolute_scores_not_order() -> None:
    small_k = rrf_fuse([["a", "b"]], k=10)
    big_k = rrf_fuse([["a", "b"]], k=100)
    assert [cid for cid, _ in small_k] == [cid for cid, _ in big_k]
    assert small_k[0][1] > big_k[0][1]


def test_empty_rankings() -> None:
    assert rrf_fuse([]) == []
    assert rrf_fuse([[], []]) == []
