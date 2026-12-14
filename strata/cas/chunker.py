"""FastCDC content-defined chunking for large artifact deduplication in CAS."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

from strata.cas.blob_store import BlobStore
from strata.cas.digest import hash_bytes
from strata.core.types import Digest

# Deterministic 256-entry Gear rolling-hash table derived via SplitMix64
def _build_gear_table() -> tuple[int, ...]:
    table: list[int] = []
    state = 0x9E3779B97F4A7C15
    for _ in range(256):
        state = (state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        z = z ^ (z >> 31)
        table.append(z)
    return tuple(table)


_GEAR = _build_gear_table()
_MASK_S = 0x0003590703530000  # More stringent mask before average size
_MASK_L = 0x0000D90003530000  # Relaxed mask after average size


@dataclass(frozen=True, slots=True)
class ChunkEntry:
    """Metadata describing a single chunk within a chunked artifact."""

    offset: int
    size: int
    digest: Digest


@dataclass(frozen=True, slots=True)
class ChunkManifest:
    """Content-addressed manifest reconstructing a large binary object from chunks."""

    manifest_digest: Digest
    whole_digest: Digest
    total_size: int
    chunks: tuple[ChunkEntry, ...]

    def __post_init__(self) -> None:
        if self.total_size < 0:
            raise ValueError("Manifest total_size must be >= 0")
        if self.whole_digest.size_bytes != self.total_size:
            raise ValueError("Manifest total_size does not match whole digest size")

        expected_offset = 0
        for chunk in self.chunks:
            if chunk.offset != expected_offset:
                raise ValueError("Manifest chunks must be contiguous and ordered")
            if chunk.size <= 0:
                raise ValueError("Manifest chunk size must be > 0")
            if chunk.digest.size_bytes != chunk.size:
                raise ValueError("Chunk size does not match chunk digest size")
            expected_offset += chunk.size

        if expected_offset != self.total_size:
            raise ValueError("Manifest chunks do not cover total_size")

    def to_bytes(self) -> bytes:
        payload = {
            "schema": 1,
            "whole_digest": self.whole_digest.to_dict(),
            "total_size": self.total_size,
            "chunks": [
                {
                    "offset": c.offset,
                    "size": c.size,
                    "digest": c.digest.to_dict(),
                }
                for c in self.chunks
            ],
        }
        return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes, manifest_digest: Digest) -> ChunkManifest:
        raw = json.loads(data.decode("utf-8"))
        chunks = tuple(
            ChunkEntry(
                offset=int(c["offset"]),
                size=int(c["size"]),
                digest=Digest.from_dict(c["digest"]),
            )
            for c in raw["chunks"]
        )
        return cls(
            manifest_digest=manifest_digest,
            whole_digest=Digest.from_dict(raw["whole_digest"]),
            total_size=int(raw["total_size"]),
            chunks=chunks,
        )


class FastCDCChunker:
    """Splits binary streams at content-defined boundaries using FastCDC."""

    def __init__(
        self,
        *,
        min_size: int = 8 * 1024,
        avg_size: int = 32 * 1024,
        max_size: int = 128 * 1024,
    ) -> None:
        if not (64 <= min_size <= avg_size <= max_size):
            raise ValueError("Chunk sizes must satisfy 64 <= min_size <= avg_size <= max_size")
        self.min_size = min_size
        self.avg_size = avg_size
        self.max_size = max_size

    def chunk_bytes(self, data: bytes) -> Iterator[tuple[int, bytes]]:
        """Yield (offset, chunk_bytes) pairs for an in-memory buffer."""
        total = len(data)
        offset = 0
        while offset < total:
            cut = self._next_boundary(data, offset, total)
            yield offset, data[offset:cut]
            offset = cut

    def chunk_stream(self, stream: BinaryIO) -> Iterator[tuple[int, bytes]]:
        """Stream-chunk a binary file handle without loading the whole file at once."""
        buf = bytearray()
        offset = 0
        read_size = self.max_size * 2
        while True:
            more = stream.read(read_size)
            if more:
                buf.extend(more)
            if not buf:
                break
            if len(buf) < self.max_size and more:
                continue
            cut = self._next_boundary(buf, 0, len(buf))
            yield offset, bytes(buf[:cut])
            del buf[:cut]
            offset += cut
            if not more and not buf:
                break

    def _next_boundary(self, data: bytes | bytearray, start: int, end: int) -> int:
        remaining = end - start
        if remaining <= self.min_size:
            return end

        limit = min(end, start + self.max_size)
        normal = min(limit, start + self.avg_size)
        pos = start + self.min_size
        fp = 0

        gear = _GEAR
        while pos < normal:
            fp = ((fp << 1) + gear[data[pos]]) & 0xFFFFFFFFFFFFFFFF
            if (fp & _MASK_S) == 0:
                return pos + 1
            pos += 1

        while pos < limit:
            fp = ((fp << 1) + gear[data[pos]]) & 0xFFFFFFFFFFFFFFFF
            if (fp & _MASK_L) == 0:
                return pos + 1
            pos += 1

        return limit


class ChunkedStore:
    """Stores and reconstructs large files in BlobStore using FastCDC deduplication."""

    def __init__(self, blob_store: BlobStore, chunker: FastCDCChunker | None = None) -> None:
        self.blob_store = blob_store
        self.chunker = chunker or FastCDCChunker()

    def put_file(self, path: Path) -> ChunkManifest:
        """Chunk a file, store unique chunks in CAS, and persist its ChunkManifest."""
        import hashlib

        whole_hash = hashlib.sha256()
        entries: list[ChunkEntry] = []
        total_size = 0

        with path.open("rb") as fh:
            for offset, chunk in self.chunker.chunk_stream(fh):
                whole_hash.update(chunk)
                chunk_digest = self.blob_store.put_bytes(chunk)
                entries.append(ChunkEntry(offset=offset, size=len(chunk), digest=chunk_digest))
                total_size += len(chunk)

        whole_digest = Digest(
            algorithm="sha256",
            hex_digest=whole_hash.hexdigest(),
            size_bytes=total_size,
        )
        temp_manifest = ChunkManifest(
            manifest_digest=whole_digest,
            whole_digest=whole_digest,
            total_size=total_size,
            chunks=tuple(entries),
        )
        manifest_bytes = temp_manifest.to_bytes()
        manifest_digest = self.blob_store.put_bytes(manifest_bytes)
        return ChunkManifest(
            manifest_digest=manifest_digest,
            whole_digest=whole_digest,
            total_size=total_size,
            chunks=tuple(entries),
        )

    def get_manifest(self, manifest_digest: Digest | str) -> ChunkManifest:
        raw = self.blob_store.get_bytes(manifest_digest, verify=True)
        dig = manifest_digest if isinstance(manifest_digest, Digest) else hash_bytes(raw)
        return ChunkManifest.from_bytes(raw, dig)

    def reconstruct_file(self, manifest_digest: Digest | str, dest_path: Path) -> Digest:
        """Reassemble all chunks referenced by manifest_digest into dest_path."""
        import hashlib

        manifest = self.get_manifest(manifest_digest)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        verifier = hashlib.sha256()
        with dest_path.open("wb") as out_fh:
            for entry in manifest.chunks:
                chunk_data = self.blob_store.get_bytes(entry.digest, verify=True)
                verifier.update(chunk_data)
                out_fh.write(chunk_data)

        if verifier.hexdigest() != manifest.whole_digest.hex_digest:
            dest_path.unlink(missing_ok=True)
            raise ValueError("Reconstructed chunked file failed whole-file SHA-256 verification")
        return manifest.whole_digest

