"""Rerank 重排：Cross-Encoder 把"查询 + 文档"一起打分，只用在少量候选上。

默认走阿里云 DashScope 的原生 rerank 接口（gte-rerank-v2）；
Jina/Cohere/硅基流动风格的 /rerank 接口通过 api_style=cohere 切换。
"""

from typing import Any, Protocol

import httpx
import structlog

from app.core.config import Settings

logger = structlog.get_logger(__name__)


class RerankUnavailableError(Exception):
    """重排失败或超时：检索降级为 RRF 排序，不做阈值截断。"""


class Reranker(Protocol):
    name: str

    async def rerank(self, query: str, documents: list[str]) -> list[float]: ...


class OrderPreservingReranker:
    """未配置重排服务时的替身：分数单调递减，保持 RRF 顺序不变。"""

    name = "none"

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        _ = (query, documents)
        return [1.0 - i * 0.001 for i in range(len(documents))]


class HttpReranker:
    def __init__(self, settings: Settings) -> None:
        self.name = settings.rerank.model
        self._api_style = settings.rerank.api_style
        self._base_url = settings.rerank.base_url
        self._client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {settings.rerank.api_key}"},
            timeout=settings.rerank.timeout_s,
        )

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        try:
            return await self._post(query, documents)
        except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
            # 超时由 httpx 的 TimeoutException（HTTPError 子类）覆盖
            logger.warning("rerank_failed", error=str(exc))
            raise RerankUnavailableError(f"重排服务不可用：{exc}") from exc

    async def _post(self, query: str, documents: list[str]) -> list[float]:
        if self._api_style == "dashscope":
            payload: dict[str, Any] = {
                "model": self.name,
                "input": {"query": query, "documents": documents},
                "parameters": {"return_documents": False, "top_n": len(documents)},
            }
            resp = await self._client.post(self._base_url, json=payload)
            resp.raise_for_status()
            results = resp.json()["output"]["results"]
        else:
            resp = await self._client.post(
                self._base_url,
                json={
                    "model": self.name,
                    "query": query,
                    "documents": documents,
                    "top_n": len(documents),
                },
            )
            resp.raise_for_status()
            results = resp.json()["results"]
        # 按 index 还原顺序，与输入文档一一对应
        scores = [0.0] * len(documents)
        for entry in results:
            scores[int(entry["index"])] = float(entry["relevance_score"])
        return scores

    async def aclose(self) -> None:
        await self._client.aclose()
