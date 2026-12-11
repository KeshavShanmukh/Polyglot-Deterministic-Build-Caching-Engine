"""Mark-and-sweep & LRU garbage collection for local CAS and Action Cache."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from strata.cas.action_cache import ActionCache
from strata.cas.blob_store import BlobStore


@dataclass(frozen=True, slots=True)
class GcReport:
    """Summary of a CAS garbage collection pass."""

    bytes_before: int
    bytes_after: int
    bytes_reclaimed: int
    blobs_removed: int
    actions_removed: int
    temp_files_removed: int
    dry_run: bool


class CasGarbageCollector:
    """Reclaims unreferenced CAS blobs and evicts oldest actions beyond budget."""

    def __init__(self, blob_store: BlobStore, action_cache: ActionCache) -> None:
        self.blob_store = blob_store
        self.action_cache = action_cache

    def collect(
        self,
        *,
        max_bytes: int,
        pinned_digests: set[str] | None = None,
        dry_run: bool = False,
    ) -> GcReport:
        """Sweep orphan blobs, evict oldest actions if over max_bytes, and clean temp files."""
        pinned = set(pinned_digests or ())
        temp_removed = self._clean_temp_files(dry_run=dry_run)

        action_records = self._load_action_records()
        referenced: set[str] = set(pinned)
        for rec in action_records:
            referenced.update(rec["digests"])

        blobs = self._scan_blobs()
        bytes_before = sum(b["size"] for b in blobs)

        blobs_removed = 0
        actions_removed = 0
        reclaimed = 0

        # Phase 1: Mark-and-sweep unreferenced blobs
        surviving_blobs: list[dict[str, object]] = []
        for blob in blobs:
            hex_id = str(blob["hex_id"])
            if hex_id not in referenced:
                blobs_removed += 1
                reclaimed += int(blob["size"])
                if not dry_run:
                    self._unlink_readonly(Path(str(blob["path"])))
            else:
                surviving_blobs.append(blob)

        # Phase 2: LRU eviction of oldest action entries if remaining size exceeds max_bytes
        remaining_bytes = sum(int(b["size"]) for b in surviving_blobs)
        if max_bytes >= 0 and remaining_bytes > max_bytes:
            # Sort oldest first
            action_records.sort(key=lambda r: float(r["mtime_ns"]))
            blob_sizes = {str(b["hex_id"]): int(b["size"]) for b in surviving_blobs}
            blob_paths = {str(b["hex_id"]): Path(str(b["path"])) for b in surviving_blobs}

            # Compute refcounts across remaining actions
            refcount: dict[str, int] = {}
            for d in pinned:
                refcount[d] = refcount.get(d, 0) + 1
            for rec in action_records:
                for d in rec["digests"]:
                    refcount[d] = refcount.get(d, 0) + 1

            for rec in action_records:
                if remaining_bytes <= max_bytes:
                    break
                actions_removed += 1
                if not dry_run:
                    Path(str(rec["path"])).unlink(missing_ok=True)
                for d in rec["digests"]:
                    refcount[d] = refcount.get(d, 0) - 1
                    if refcount[d] <= 0 and d in blob_sizes:
                        size = blob_sizes.pop(d)
                        remaining_bytes -= size
                        reclaimed += size
                        blobs_removed += 1
                        if not dry_run:
                            self._unlink_readonly(blob_paths[d])

        bytes_after = max(0, bytes_before - reclaimed)
        return GcReport(
            bytes_before=bytes_before,
            bytes_after=bytes_after,
            bytes_reclaimed=reclaimed,
            blobs_removed=blobs_removed,
            actions_removed=actions_removed,
            temp_files_removed=temp_removed,
            dry_run=dry_run,
        )

    def _clean_temp_files(self, *, dry_run: bool) -> int:
        removed = 0
        tmp_dir = self.blob_store.tmp_dir
        if not tmp_dir.exists():
            return 0
        for p in tmp_dir.iterdir():
            if p.is_file():
                removed += 1
                if not dry_run:
                    self._unlink_readonly(p)
        return removed

    def _load_action_records(self) -> list[dict[str, object]]:
        records: list[dict[str, object]] = []
        actions_dir = self.action_cache.actions_dir
        if not actions_dir.exists():
            return records
        for shard in actions_dir.iterdir():
            if not shard.is_dir():
                continue
            for entry in shard.iterdir():
                if not (entry.is_file() and entry.suffix == ".json"):
                    continue
                try:
                    st = entry.stat()
                    raw = json.loads(entry.read_text(encoding="utf-8"))
                    res = raw.get("result", {})
                    digests: list[str] = []
                    for out in res.get("outputs", ()):
                        d = out.get("digest", {}).get("hex_digest")
                        if d:
                            digests.append(str(d))
                    for stream_key in ("stdout_digest", "stderr_digest"):
                        sd = res.get(stream_key)
                        if isinstance(sd, dict) and sd.get("hex_digest"):
                            digests.append(str(sd["hex_digest"]))
                    records.append(
                        {
                            "path": str(entry),
                            "mtime_ns": st.st_mtime_ns,
                            "digests": digests,
                        }
                    )
                except (OSError, json.JSONDecodeError, AttributeError):
                    continue
        return records

    def _scan_blobs(self) -> list[dict[str, object]]:
        blobs: list[dict[str, object]] = []
        objects_dir = self.blob_store.objects_dir
        if not objects_dir.exists():
            return blobs
        for shard in objects_dir.iterdir():
            if not shard.is_dir():
                continue
            for obj in shard.iterdir():
                if obj.is_file():
                    st = obj.stat()
                    blobs.append(
                        {
                            "hex_id": obj.name,
                            "path": str(obj),
                            "size": st.st_size,
                            "mtime_ns": st.st_mtime_ns,
                        }
                    )
        return blobs

    @staticmethod
    def _unlink_readonly(path: Path) -> None:
        try:
            os.chmod(path, path.stat().st_mode | stat.S_IWUSR)
        except OSError:
            pass
        path.unlink(missing_ok=True)

