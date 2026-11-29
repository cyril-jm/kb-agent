"""Embedding 客户端：协议 + OpenAI 兼容实现（批处理、信号量限流、指数退避重试）。"""

import asyncio
from typing import Protocol

import httpx
import structlog

from app.core.config import Settings

logger = structlog.get_logger(__name__)

_MAX_ATTEMPTS = 3


class Embedder(Protocol):
    dim: int
    name: str

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


class OpenAICompatibleEmbedder:
    def __init__(self, settings: Settings, *, max_concurrency: int = 4) -> None:
        self.dim = settings.embedding.dim
        self.name = settings.embedding.model
        self._batch_size = settings.embedding.batch_size
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._client = httpx.AsyncClient(
            base_url=settings.embedding.base_url,
            headers={"Authorization": f"Bearer {settings.embedding.api_key}"},
            timeout=30.0,
        )

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        batches = [
            texts[start : start + self._batch_size]
            for start in range(0, len(texts), self._batch_size)
        ]
        results = await asyncio.gather(*(self._embed_batch(batch) for batch in batches))
        return [vector for batch in results for vector in batch]

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed_batch([text]))[0]

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        async with self._semaphore:
            for attempt in range(_MAX_ATTEMPTS):
                try:
                    resp = await self._client.post(
                        "/embeddings", json={"model": self.name, "input": batch}
                    )
                    resp.raise_for_status()
                    data = resp.json()["data"]
                    # 按 index 还原顺序，接口不保证返回顺序
                    return [
                        item["embedding"] for item in sorted(data, key=lambda entry: entry["index"])
                    ]
                except (httpx.HTTPError, KeyError, ValueError, IndexError) as exc:
                    if attempt == _MAX_ATTEMPTS - 1:
                        raise
                    delay = 2**attempt
                    logger.warning(
                        "embedding_retry", attempt=attempt + 1, delay_s=delay, error=str(exc)
                    )
                    await asyncio.sleep(delay)
        raise RuntimeError("unreachable")

    async def aclose(self) -> None:
        await self._client.aclose()
