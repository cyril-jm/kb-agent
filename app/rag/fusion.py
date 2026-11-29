"""RRF 融合：只用排名，不受两路分数量纲影响，也没有需要训练的参数。"""

from collections import defaultdict
from collections.abc import Hashable, Sequence


def rrf_fuse[T: Hashable](
    rankings: Sequence[Sequence[T]],
    k: int = 60,
    weights: Sequence[float] | None = None,
) -> list[tuple[T, float]]:
    """score(d) = Σ_i w_i / (C + rank_i(d))

    对每个分块，把它在各路结果里的名次换算成 1 / (k + 名次) 后相加。
    """
    scores: defaultdict[T, float] = defaultdict(float)
    for i, ranking in enumerate(rankings):
        weight = weights[i] if weights is not None else 1.0
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += weight / (k + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)
