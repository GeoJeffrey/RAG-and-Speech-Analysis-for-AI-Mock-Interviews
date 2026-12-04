"""Private file storage. Files are stored under random keys and are only ever
returned through an endpoint that checks the owner. Swap LocalStorage for an
S3/MinIO implementation with the same three methods when deploying."""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from ..settings import get_settings


class LocalStorage:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root or get_settings().storage_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError("invalid storage key")
        return path

    def save(self, data: bytes, suffix: str, prefix: str) -> str:
        key = f"{prefix}/{uuid.uuid4().hex}{suffix}"
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def path(self, key: str) -> Path:
        return self._path(key)

    def delete_prefix(self, prefix: str) -> None:
        target = self._path(prefix)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


storage = LocalStorage()
