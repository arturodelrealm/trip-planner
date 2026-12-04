"""Document storage: one interface, a local filesystem implementation chosen from settings.

Storage only keeps bytes under a key. Hashes, statuses and formats belong to the caller.
"""

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Protocol

from app.core.config import Settings


class StoredFileMissing(Exception):
    pass


class DocumentStorage(Protocol):
    async def write(self, key: str, content: bytes) -> None:
        """Stores `content` under `key` atomically: a reader sees the old file, the complete
        new file, or none, never a partial one."""
        ...

    async def read(self, key: str) -> bytes:
        """Raises `StoredFileMissing` when nothing is stored under `key`."""
        ...


class LocalDocumentStorage:
    def __init__(self, root: Path) -> None:
        self._root = root

    async def write(self, key: str, content: bytes) -> None:
        await asyncio.to_thread(self._write, key, content)

    async def read(self, key: str) -> bytes:
        try:
            return await asyncio.to_thread(self._path(key).read_bytes)
        except FileNotFoundError as exc:
            raise StoredFileMissing(key) from exc

    def _path(self, key: str) -> Path:
        path = self._root / key
        if path.parent != self._root:
            raise ValueError(f"invalid storage key: {key!r}")
        return path

    def _write(self, key: str, content: bytes) -> None:
        target = self._path(key)
        self._root.mkdir(parents=True, exist_ok=True)
        # The temporary file sits next to the target, so the rename stays on one filesystem
        # and is atomic.
        descriptor, temporary = tempfile.mkstemp(dir=self._root, prefix=f".{key}.", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, target)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        # Persist the rename itself, not only the file's bytes.
        directory = os.open(self._root, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def build_document_storage(settings: Settings) -> DocumentStorage:
    return LocalDocumentStorage(settings.document_storage_dir)
