import tempfile
import unittest
from pathlib import Path
from strata.cas.digest import hash_bytes, hash_file

class TestFileHashRegression(unittest.TestCase):
    def test_file_hash_matches_memory_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "payload.bin"
            payload = bytes(range(256)) * 4
            path.write_bytes(payload)
            self.assertEqual(hash_file(path), hash_bytes(payload))

    def test_empty_file_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.bin"
            path.write_bytes(b"")
            self.assertEqual(hash_file(path), hash_bytes(b""))

if __name__ == "__main__":
    unittest.main()