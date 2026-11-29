"""对象存储协议与本地卷实现。协议可替换为 S3 / MinIO。"""

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol


class ObjectStorage(Protocol):
    async def save(self, content: bytes, original_ext: str) -> str: ...

    def path_of(self, storage_key: str) -> Path: ...

    async def delete(self, storage_key: str) -> None: ...


class LocalStorage:
    """路径为 {RAW_DIR}/{yyyy}/{mm}/{uuid}{ext}，目录按上传时间分桶，文件名不含用户输入。"""

    def __init__(self, raw_dir: str) -> None:
        self._base = Path(raw_dir)

    async def save(self, content: bytes, original_ext: str) -> str:
        now = datetime.now(UTC)
        ext = original_ext if original_ext.startswith(".") else f".{original_ext}"
        key = f"{now:%Y/%m}/{uuid.uuid4().hex}{ext}"
        path = self._base / key
        # 文件读写放到线程池，避免阻塞事件循环
        await asyncio.to_thread(self._write, path, content)
        return key

    def path_of(self, storage_key: str) -> Path:
        return self._base / storage_key

    async def delete(self, storage_key: str) -> None:
        path = self._base / storage_key
        await asyncio.to_thread(path.unlink, True)

    @staticmethod
    def _write(path: Path, content: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
