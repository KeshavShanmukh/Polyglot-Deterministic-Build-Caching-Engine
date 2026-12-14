"""Unit tests for Content-Addressable Storage, Merkle trees, Action Cache, fsck, and GC."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from strata.cas.action_cache import ActionCache
from strata.cas.blob_store import BlobStore
from strata.cas.digest import StatCache, hash_bytes, hash_tree
from strata.cas.gc import CasGarbageCollector
from strata.core.types import ActionResult, OutputArtifact


class TestContentAddressableStorage(unittest.TestCase):

    def test_action_cache_rejects_invalid_action_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = BlobStore(root / "cas", compress=False)
            cache = ActionCache(root / "cas", store)

            valid_key = "ab" * 32
            self.assertEqual(
                cache.entry_path(valid_key),
                cache.actions_dir / "ab" / f"{valid_key}.json",
            )

            invalid_keys = (
                "",
                "a" * 63,
                "a" * 65,
                "g" * 64,
                "A" * 64,
                "../" + "a" * 61,
            )
            for key in invalid_keys:
                with self.subTest(action_key=key):
                    with self.assertRaises(ValueError):
                        cache.entry_path(key)

    def test_blob_store_put_get_and_fsck_repair(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = BlobStore(Path(tmp) / "cas", compress=True)
            d1 = store.put_bytes(b"hello deterministic world")
            self.assertTrue(store.contains(d1))
            self.assertEqual(store.get_bytes(d1), b"hello deterministic world")

            # Corrupt blob on disk and verify fsck catches + repairs it
            blob_path = store.blob_path(d1)
            os.chmod(blob_path, 0o644)
            blob_path.write_bytes(b"STRR1corrupted")

            report = store.fsck(repair=False)
            self.assertEqual(report.total_blobs, 1)
            self.assertEqual(report.corrupt_blobs, (d1.hex_digest,))

            repaired = store.fsck(repair=True)
            self.assertEqual(repaired.corrupt_blobs, (d1.hex_digest,))
            self.assertFalse(store.contains(d1))

    def test_merkle_tree_order_independence(self) -> None:
        d_a = hash_bytes(b"alpha")
        d_b = hash_bytes(b"beta")
        t1 = hash_tree([("b.txt", d_b, False), ("a.txt", d_a, True)])
        t2 = hash_tree([("a.txt", d_a, True), ("b.txt", d_b, False)])
        self.assertEqual(t1, t2)

    def test_stat_cache_tracks_modifications(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root / "input.txt"
            f.write_text("v1", encoding="utf-8")
            sc = StatCache(root / "stat.json")
            dig1 = sc.get_or_hash(f)
            sc.flush()

            sc2 = StatCache(root / "stat.json")
            self.assertEqual(sc2.get_or_hash(f), dig1)

            time.sleep(0.02)
            f.write_text("v2-changed", encoding="utf-8")
            dig2 = sc2.get_or_hash(f)
            self.assertNotEqual(dig1, dig2)

    def test_gc_sweeps_orphans_and_evicts_lru_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cas_dir = Path(tmp) / "cas"
            store = BlobStore(cas_dir, compress=False)
            cache = ActionCache(cas_dir, store)

            orphan = store.put_bytes(b"orphan-blob" * 10)
            d_old = store.put_bytes(b"A" * 200)
            d_new = store.put_bytes(b"B" * 200)

            res_old = ActionResult(
                action_key="11" * 32,
                target_id="//:old",
                exit_code=0,
                outputs=(OutputArtifact("old.bin", d_old),),
            )
            cache.store(res_old)
            time.sleep(0.02)
            res_new = ActionResult(
                action_key="22" * 32,
                target_id="//:new",
                exit_code=0,
                outputs=(OutputArtifact("new.bin", d_new),),
            )
            cache.store(res_new)

            gc = CasGarbageCollector(store, cache)
            # Budget allows only ~1 blob of 205 bytes, so orphan and old action must be evicted
            report = gc.collect(max_bytes=250)
            self.assertFalse(store.contains(orphan))
            self.assertFalse(store.contains(d_old))
            self.assertTrue(store.contains(d_new))
            self.assertIsNone(cache.lookup("11" * 32))
            self.assertIsNotNone(cache.lookup("22" * 32))
            self.assertGreaterEqual(report.blobs_removed, 2)


if __name__ == "__main__":
    unittest.main()

