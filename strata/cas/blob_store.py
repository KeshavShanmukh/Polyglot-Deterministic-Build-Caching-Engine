"""Two-level sharded Content-Addressable Blob Store with atomic writes and fsck."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import threading
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from strata.cas.digest import hash_bytes, hash_file
from strata.core.errors import CasCorruptionError
from strata.core.types import Digest

_MAGIC_ZLIB = b"STRZ1"
_MAGIC_RAW = b"STRR1"
_HEADER_LEN = 5


@dataclass(frozen=True, slots=True)
class FsckReport:
    """Integrity verification summary for stored CAS blobs."""

    total_blobs: int
    valid_blobs: int
    corrupt_blobs: tuple[str, ...]
    total_bytes_on_disk: int


class BlobStore:
    """Content-addressable storage for immutable binary blobs."""

    def __init__(
        self,
        root_dir: Path,
        *,
        compress: bool = True,
        use_hardlinks: bool = True,
    ) -> None:
        self.root_dir = root_dir.resolve()
        self.objects_dir = self.root_dir / "objects"
        self.tmp_dir = self.root_dir / "tmp"
        self.compress = compress
        self.use_hardlinks = use_hardlinks
        self._lock = threading.Lock()
        self._bytes_written = 0
        self._bytes_read = 0
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

    @property
    def bytes_written(self) -> int:
        with self._lock:
            return self._bytes_written

    @property
    def bytes_read(self) -> int:
        with self._lock:
            return self._bytes_read

    def blob_path(self, digest: Digest | str) -> Path:
        """Compute a validated sharded object path for a SHA-256 digest."""
        if isinstance(digest, Digest):
            if digest.algorithm != "sha256":
                raise ValueError(f"Unsupported CAS digest algorithm: {digest.algorithm}")
            hex_id = digest.hex_digest
        else:
            hex_id = digest

        if not isinstance(hex_id, str) or re.fullmatch(r"[0-9a-f]{64}", hex_id) is None:
            raise ValueError("CAS digest must be exactly 64 lowercase hexadecimal characters")

        return self.objects_dir / hex_id[:2] / hex_id

    def contains(self, digest: Digest | str) -> bool:
        return self.blob_path(digest).is_file()

    def put_bytes(self, data: bytes) -> Digest:
        """Store raw bytes in CAS, returning its SHA-256 Digest."""
        digest = hash_bytes(data)
        target = self.blob_path(digest)
        if target.is_file():
            return digest

        payload = (_MAGIC_ZLIB + zlib.compress(data, level=6)) if self.compress else (_MAGIC_RAW + data)
        self._atomic_write_blob(target, payload)
        with self._lock:
            self._bytes_written += len(payload)
        return digest

    def put_file(self, src_path: Path) -> Digest:
        """Store a consistent snapshot of a file in CAS and return its Digest."""
        data = src_path.read_bytes()
        digest = hash_bytes(data)
        target = self.blob_path(digest)
        if target.is_file():
            return digest

        payload = (_MAGIC_ZLIB + zlib.compress(data, level=6)) if self.compress else (_MAGIC_RAW + data)
        self._atomic_write_blob(target, payload)
        with self._lock:
            self._bytes_written += len(payload)
        return digest

    def get_bytes(self, digest: Digest | str, *, verify: bool = True) -> bytes:
        """Retrieve and optionally verify blob contents by digest."""
        hex_id = digest.hex_digest if isinstance(digest, Digest) else digest
        path = self.blob_path(hex_id)
        if not path.is_file():
            raise FileNotFoundError(f"CAS blob missing: {hex_id}")

        raw = path.read_bytes()
        with self._lock:
            self._bytes_read += len(raw)

        data = self._decode_payload(raw, hex_id)
        if verify:
            actual = hashlib.sha256(data).hexdigest()
            if actual != hex_id:
                raise CasCorruptionError(
                    f"CAS blob {hex_id} failed integrity check (actual {actual})",
                    hint="Run 'strata cache fsck --repair' or clear corrupt cache entries.",
                )
        return data

    def materialize(
        self,
        digest: Digest,
        dest_path: Path,
        *,
        executable: bool = False,
        read_only: bool = False,
    ) -> None:
        """Extract a CAS blob to dest_path cleanly and deterministically."""
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if dest_path.exists() or dest_path.is_symlink():
            self._make_writable(dest_path)
            dest_path.unlink()

        blob = self.blob_path(digest)
        if not blob.is_file():
            raise FileNotFoundError(f"CAS blob missing: {digest.hex_digest}")

        data = self.get_bytes(digest, verify=True)
        tmp_out = dest_path.parent / f".strata-mat-{uuid.uuid4().hex}"
        try:
            tmp_out.write_bytes(data)
            self._apply_permissions(tmp_out, executable=executable, read_only=read_only)
            os.replace(tmp_out, dest_path)
        finally:
            if tmp_out.exists():
                self._make_writable(tmp_out)
                tmp_out.unlink(missing_ok=True)

    def fsck(self, *, repair: bool = False) -> FsckReport:
        """Verify every blob in the store against its SHA-256 content address."""
        total = 0
        valid = 0
        corrupt: list[str] = []
        total_bytes = 0

        if not self.objects_dir.exists():
            return FsckReport(0, 0, (), 0)

        for shard in sorted(self.objects_dir.iterdir()):
            if not shard.is_dir():
                continue
            for obj in sorted(shard.iterdir()):
                if not obj.is_file():
                    continue
                total += 1
                total_bytes += obj.stat().st_size
                hex_id = obj.name
                try:
                    self.get_bytes(hex_id, verify=True)
                    valid += 1
                except (CasCorruptionError, zlib.error, OSError):
                    corrupt.append(hex_id)
                    if repair:
                        self._make_writable(obj)
                        obj.unlink(missing_ok=True)

        return FsckReport(
            total_blobs=total,
            valid_blobs=valid,
            corrupt_blobs=tuple(corrupt),
            total_bytes_on_disk=total_bytes,
        )

    def _atomic_write_blob(self, target: Path, payload: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.tmp_dir / f"{target.name}.{uuid.uuid4().hex}.tmp"
        try:
            tmp_path.write_bytes(payload)
            if target.is_file():
                tmp_path.unlink(missing_ok=True)
                return
            os.replace(tmp_path, target)
            # Mark stored blob read-only to prevent accidental mutation
            self._apply_permissions(target, executable=False, read_only=True)
        finally:
            tmp_path.unlink(missing_ok=True)

    @staticmethod
    def _decode_payload(raw: bytes, hex_id: str) -> bytes:
        if raw.startswith(_MAGIC_ZLIB):
            try:
                return zlib.decompress(raw[_HEADER_LEN:])
            except zlib.error as exc:
                raise CasCorruptionError(f"Corrupt compressed CAS blob {hex_id}: {exc}") from exc
        if raw.startswith(_MAGIC_RAW):
            return raw[_HEADER_LEN:]
        # Backwards/raw compatibility if uncompressed without header
        return raw

    @staticmethod
    def _make_writable(path: Path) -> None:
        try:
            current = path.stat().st_mode
            os.chmod(path, current | stat.S_IWUSR)
        except OSError:
            pass

    @staticmethod
    def _apply_permissions(path: Path, *, executable: bool, read_only: bool) -> None:
        try:
            if os.name == "nt":
                mode = stat.S_IREAD if read_only else (stat.S_IREAD | stat.S_IWRITE)
                os.chmod(path, mode)
            else:
                base = stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH
                if not read_only:
                    base |= stat.S_IWUSR
                if executable:
                    base |= stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
                os.chmod(path, base)
        except OSError:
            pass

