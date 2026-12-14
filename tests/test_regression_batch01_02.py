import unittest
from strata.cas.digest import hash_bytes, hash_tree

class TestMerklePathRegression(unittest.TestCase):
    def test_windows_and_posix_separators_are_canonicalized(self):
        digest = hash_bytes(b"same-content")
        windows = hash_tree([(r"src\module\file.py", digest, False)])
        posix = hash_tree([("src/module/file.py", digest, False)])
        self.assertEqual(windows, posix)

    def test_entry_order_does_not_change_root(self):
        a = hash_bytes(b"a")
        b = hash_bytes(b"b")
        first = hash_tree([("b.txt", b, False), ("a.txt", a, True)])
        second = hash_tree([("a.txt", a, True), ("b.txt", b, False)])
        self.assertEqual(first, second)

if __name__ == "__main__":
    unittest.main()