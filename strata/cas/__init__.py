"""Content-addressable local storage: digests, Merkle trees, blobs, action cache, and GC."""

from strata.cas.action_cache import ActionCache
from strata.cas.binary_index import BinaryCasIndex
from strata.cas.blob_store import BlobStore
from strata.cas.chunker import ChunkedStore, ChunkManifest, FastCDCChunker
from strata.cas.digest import StatCache, hash_bytes, hash_file, hash_tree, is_executable
from strata.cas.gc import CasGarbageCollector, GcReport

__all__ = [
    "ActionCache",
    "BinaryCasIndex",
    "BlobStore",
    "CasGarbageCollector",
    "ChunkManifest",
    "ChunkedStore",
    "FastCDCChunker",
    "GcReport",
    "StatCache",
    "hash_bytes",
    "hash_file",
    "hash_tree",
    "is_executable",
]

