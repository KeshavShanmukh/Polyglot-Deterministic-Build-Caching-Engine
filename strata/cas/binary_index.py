"""Compact binary CAS index with sorted binary-search lookup and CRC32 integrity."""

from __future__ import annotations

import os
import struct
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

_MAGIC = b"STIX"
_VERSION = 1
_HEADER_FMT = "<4sHHI"  # magic(4), version(2), flags(2), count(4)
_HEADER_SIZE = struct.calcsize(_HEADER_FMT)
# Fixed 52-byte record: sha256_raw(32) + size(8) + mtime_ns(8) + flags(4)
_RECORD_FMT = "<32sQQI"
_RECORD_SIZE = struct.calcsize(_RECORD_FMT)
_TRAILER_FMT = "<I"  # CRC32 over header + records
_TRAILER_SIZE = struct.calcsize(_TRAILER_FMT)

FLAG_COMPRESSED = 1 << 0
FLAG_CHUNK_MANIFEST = 1 << 1


@dataclass(frozen=True, slots=True)
class IndexRecord:
    """Single object index entry stored in the binary index."""

    digest_bytes: bytes
    size_bytes: int
    last_access_ns: int
    flags: int

    @property
    def hex_digest(self) -> str:
        return self.digest_bytes.hex()


class BinaryCasIndex:
    """Thread-safe binary index supporting O(log N) lookup and atomic persistence."""

    def __init__(self, index_path: Path) -> None:
        self.index_path = index_path.resolve()
        self._lock = threading.Lock()
        self._records: dict[bytes, IndexRecord] = {}
        self._dirty = False
        if self.index_path.is_file():
            self._load()

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)

    def put(
        self,
        hex_digest: str,
        size_bytes: int,
        *,
        last_access_ns: int = 0,
        compressed: bool = True,
        is_manifest: bool = False,
    ) -> None:
        raw_dig = bytes.fromhex(hex_digest)
        if len(raw_dig) != 32:
            raise ValueError(f"Expected 32-byte SHA-256 digest, got {len(raw_dig)}")
        flags = (FLAG_COMPRESSED if compressed else 0) | (FLAG_CHUNK_MANIFEST if is_manifest else 0)
        rec = IndexRecord(raw_dig, size_bytes, last_access_ns, flags)
        with self._lock:
            self._records[raw_dig] = rec
            self._dirty = True

    def get(self, hex_digest: str) -> Optional[IndexRecord]:
        raw_dig = bytes.fromhex(hex_digest)
        with self._lock:
            return self._records.get(raw_dig)

    def remove(self, hex_digest: str) -> bool:
        raw_dig = bytes.fromhex(hex_digest)
        with self._lock:
            if raw_dig in self._records:
                del self._records[raw_dig]
                self._dirty = True
                return True
            return False

    def iter_records(self) -> Iterator[IndexRecord]:
        with self._lock:
            items = sorted(self._records.values(), key=lambda r: r.digest_bytes)
        yield from items

    def flush(self) -> None:
        """Write sorted fixed-width binary index with CRC32 trailer atomically."""
        with self._lock:
            if not self._dirty and self.index_path.is_file():
                return
            sorted_recs = sorted(self._records.values(), key=lambda r: r.digest_bytes)
            buf = bytearray(_HEADER_SIZE + len(sorted_recs) * _RECORD_SIZE + _TRAILER_SIZE)
            struct.pack_into(_HEADER_FMT, buf, 0, _MAGIC, _VERSION, 0, len(sorted_recs))
            offset = _HEADER_SIZE
            for rec in sorted_recs:
                struct.pack_into(
                    _RECORD_FMT,
                    buf,
                    offset,
                    rec.digest_bytes,
                    rec.size_bytes,
                    rec.last_access_ns,
                    rec.flags,
                )
                offset += _RECORD_SIZE
            crc = zlib.crc32(memoryview(buf)[:offset]) & 0xFFFFFFFF
            struct.pack_into(_TRAILER_FMT, buf, offset, crc)
            self._dirty = False

        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".stix.tmp")
        tmp.write_bytes(buf)
        os.replace(tmp, self.index_path)

    def _load(self) -> None:
        raw = self.index_path.read_bytes()
        if len(raw) < _HEADER_SIZE + _TRAILER_SIZE:
            raise ValueError("Corrupt binary CAS index: truncated header")
        magic, version, _, count = struct.unpack_from(_HEADER_FMT, raw, 0)
        if magic != _MAGIC or version != _VERSION:
            raise ValueError(f"Unsupported binary CAS index header: {magic!r} v{version}")

        expected_len = _HEADER_SIZE + count * _RECORD_SIZE + _TRAILER_SIZE
        if len(raw) != expected_len:
            raise ValueError(f"Corrupt binary CAS index length: expected {expected_len}, got {len(raw)}")

        body_end = _HEADER_SIZE + count * _RECORD_SIZE
        (stored_crc,) = struct.unpack_from(_TRAILER_FMT, raw, body_end)
        actual_crc = zlib.crc32(memoryview(raw)[:body_end]) & 0xFFFFFFFF
        if stored_crc != actual_crc:
            raise ValueError("Corrupt binary CAS index: CRC32 mismatch")

        records: dict[bytes, IndexRecord] = {}
        offset = _HEADER_SIZE
        for _ in range(count):
            dig, size, ts, flags = struct.unpack_from(_RECORD_FMT, raw, offset)
            records[dig] = IndexRecord(dig, size, ts, flags)
            offset += _RECORD_SIZE
        self._records = records

    @classmethod
    def binary_search_file(cls, index_path: Path, hex_digest: str) -> Optional[IndexRecord]:
        """Query a validated on-disk index using binary search."""
        try:
            needle = bytes.fromhex(hex_digest)
            if len(needle) != 32:
                return None

            raw = index_path.read_bytes()
            if len(raw) < _HEADER_SIZE + _TRAILER_SIZE:
                return None

            magic, version, _, count = struct.unpack_from(_HEADER_FMT, raw, 0)
            if magic != _MAGIC or version != _VERSION:
                return None

            body_end = _HEADER_SIZE + count * _RECORD_SIZE
            expected_len = body_end + _TRAILER_SIZE
            if len(raw) != expected_len:
                return None

            (stored_crc,) = struct.unpack_from(_TRAILER_FMT, raw, body_end)
            actual_crc = zlib.crc32(memoryview(raw)[:body_end]) & 0xFFFFFFFF
            if stored_crc != actual_crc:
                return None

            lo, hi = 0, count - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                offset = _HEADER_SIZE + mid * _RECORD_SIZE
                dig, size, ts, flags = struct.unpack_from(_RECORD_FMT, raw, offset)
                if dig == needle:
                    return IndexRecord(dig, size, ts, flags)
                if dig < needle:
                    lo = mid + 1
                else:
                    hi = mid - 1
            return None
        except (OSError, ValueError, struct.error):
            return None
