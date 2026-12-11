"""Cryptographic SHA-256 digesting, Merkle tree serialization, and stat cache."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from strata.core.types import Digest

_CHUNK_SIZE = 1024 * 256  # 256 KiB streaming buffer


def hash_bytes(data: bytes) -> Digest:
    """Compute SHA-256 Digest for an in-memory byte buffer."""
    h = hashlib.sha256()
    h.update(data)
    return Digest(algorithm="sha256", hex_digest=h.hexdigest(), size_bytes=len(data))


def hash_file(path: Path) -> Digest:
    """Stream-hash a file without loading its entire contents into memory."""
    h = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK_SIZE):
            h.update(chunk)
            total += len(chunk)
    return Digest(algorithm="sha256", hex_digest=h.hexdigest(), size_bytes=total)


def is_executable(path: Path) -> bool:
    """Detect executable status cross-platform."""
    if os.name == "nt":
        return path.suffix.lower() in {".exe", ".bat", ".cmd", ".ps1"}
    try:
        mode = path.stat().st_mode
        return bool(mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
    except OSError:
        return False


def hash_tree(entries: Iterable[tuple[str, Digest, bool]]) -> Digest:
    """Compute a canonical Merkle-tree root digest over sorted (rel_path, Digest, executable) tuples."""
    canonical = sorted(
        (
            {
                "path": rel_path.replace("\\", "/"),
                "sha256": digest.hex_digest,
                "size": digest.size_bytes,
                "exec": executable,
            }
            for rel_path, digest, executable in entries
        ),
        key=lambda item: str(item["path"]),
    )
    encoded = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hash_bytes(encoded)


@dataclass(frozen=True, slots=True)
class _StatEntry:
    mtime_ns: int
    size_bytes: int
    inode: int
    hex_digest: str


class StatCache:
    """Persistent mtime/size/inode sidecar cache avoiding redundant SHA-256 reads."""

    def __init__(self, index_path: Path) -> None:
        self._index_path = index_path
        self._lock = threading.Lock()
        self._entries: dict[str, _StatEntry] = {}
        self._dirty = False
        self._load()

    def _load(self) -> None:
        if not self._index_path.is_file():
            return
        try:
            raw = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        for path_key, val in raw.items():
            if not isinstance(val, dict):
                continue
            try:
                self._entries[str(path_key)] = _StatEntry(
                    mtime_ns=int(val["mtime_ns"]),
                    size_bytes=int(val["size_bytes"]),
                    inode=int(val.get("inode", 0)),
                    hex_digest=str(val["hex_digest"]),
                )
            except (KeyError, ValueError, TypeError):
                continue

    def get_or_hash(self, path: Path) -> Digest:
        """Return cached digest if stat metadata matches, otherwise stream-hash and record."""
        resolved = path.resolve()
        st = resolved.stat()
        key = resolved.as_posix()
        with self._lock:
            cached = self._entries.get(key)
            if (
                cached is not None
                and cached.mtime_ns == st.st_mtime_ns
                and cached.size_bytes == st.st_size
                and cached.inode == st.st_ino
            ):
                return Digest(algorithm="sha256", hex_digest=cached.hex_digest, size_bytes=cached.size_bytes)

        digest = hash_file(resolved)
        with self._lock:
            self._entries[key] = _StatEntry(
                mtime_ns=st.st_mtime_ns,
                size_bytes=st.st_size,
                inode=st.st_ino,
                hex_digest=digest.hex_digest,
            )
            self._dirty = True
        return digest

    def flush(self) -> None:
        """Atomically persist stat cache entries to disk if modified."""
        with self._lock:
            if not self._dirty:
                return
            payload = {
                k: {
                    "mtime_ns": v.mtime_ns,
                    "size_bytes": v.size_bytes,
                    "inode": v.inode,
                    "hex_digest": v.hex_digest,
                }
                for k, v in self._entries.items()
            }
            self._dirty = False

        self._index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, self._index_path)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._dirty = False
        if self._index_path.exists():
            self._index_path.unlink(missing_ok=True)

