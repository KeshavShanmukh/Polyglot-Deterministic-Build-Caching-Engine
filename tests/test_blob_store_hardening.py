"""Regression tests for CAS digest validation and file snapshot consistency."""

import tempfile
import unittest
from pathlib import Path

from strata.cas.blob_store import BlobStore
from strata.cas.digest import hash_bytes


class BlobStoreHardeningTests(unittest.TestCase):
    def test_rejects_path_traversal_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            store = BlobStore(Path(directory))
            with self.assertRaises(ValueError):
                store.blob_path("../outside")

    def test_rejects_wrong_length_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            store = BlobStore(Path(directory))
            with self.assertRaises(ValueError):
                store.blob_path("a" * 63)

    def test_rejects_non_hex_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            store = BlobStore(Path(directory))
            with self.assertRaises(ValueError):
                store.blob_path("g" * 64)

    def test_put_file_stores_content_matching_returned_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = BlobStore(root / "cas")
            source = root / "input.bin"
            expected = b"consistent file snapshot"
            source.write_bytes(expected)

            digest = store.put_file(source)

            self.assertEqual(digest, hash_bytes(expected))
            self.assertEqual(store.get_bytes(digest), expected)


if __name__ == "__main__":
    unittest.main()
