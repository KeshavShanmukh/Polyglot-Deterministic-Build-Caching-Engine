"""Persistent Action Cache mapping deterministic ActionKeys to ActionResults."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from strata.cas.blob_store import BlobStore
from strata.core.types import ActionResult, CacheHitKind


class ActionCache:
    """Sharded JSON action cache verifying that all referenced output blobs still exist."""

    SCHEMA_VERSION = 1

    def __init__(self, root_dir: Path, blob_store: BlobStore) -> None:
        self.root_dir = root_dir.resolve()
        self.actions_dir = self.root_dir / "actions"
        self.blob_store = blob_store
        self._lock = threading.Lock()
        self.actions_dir.mkdir(parents=True, exist_ok=True)

    def entry_path(self, action_key: str) -> Path:
        """Return the sharded path for a canonical SHA-256 action key."""
        if (
            not isinstance(action_key, str)
            or len(action_key) != 64
            or any(char not in "0123456789abcdef" for char in action_key)
        ):
            raise ValueError("action_key must be exactly 64 lowercase hexadecimal characters")
        return self.actions_dir / action_key[:2] / f"{action_key}.json"

    def lookup(self, action_key: str) -> Optional[ActionResult]:
        """Return cached ActionResult if present and all output blobs exist in CAS."""
        path = self.entry_path(action_key)
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

        if not isinstance(raw, dict) or raw.get("schema") != self.SCHEMA_VERSION:
            return None

        try:
            result = ActionResult.from_dict(raw["result"], cache_hit=CacheHitKind.ACTION_CACHE)
        except (KeyError, ValueError, TypeError):
            return None

        if result.exit_code != 0:
            return None

        for artifact in result.outputs:
            if not self.blob_store.contains(artifact.digest):
                return None

        # Touch mtime so LRU garbage collector knows this action entry was recently used
        try:
            os.utime(path, None)
        except OSError:
            pass
        return result

    def store(self, result: ActionResult) -> None:
        """Atomically persist a successful ActionResult into the Action Cache."""
        if result.exit_code != 0:
            return
        path = self.entry_path(result.action_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": self.SCHEMA_VERSION,
            "stored_at_ns": time.time_ns(),
            "result": result.to_dict(),
        }
        tmp = path.parent / f".{result.action_key}.{uuid.uuid4().hex}.tmp"
        with self._lock:
            try:
                tmp.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="utf-8")
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)

    def invalidate(self, action_key: str) -> bool:
        path = self.entry_path(action_key)
        if path.is_file():
            path.unlink(missing_ok=True)
            return True
        return False

    def count(self) -> int:
        total = 0
        if not self.actions_dir.exists():
            return 0
        for shard in self.actions_dir.iterdir():
            if shard.is_dir():
                total += sum(1 for p in shard.iterdir() if p.is_file() and p.suffix == ".json")
        return total

