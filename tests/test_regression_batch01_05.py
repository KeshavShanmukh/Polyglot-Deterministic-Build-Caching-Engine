import unittest
from strata.toolchains.depfile import parse_depfile

class TestDepfileEscapedSpaceRegression(unittest.TestCase):
    def test_multiple_targets_and_escaped_prerequisite(self):
        rules = parse_depfile(r"main.o main.d: main.c include/my\ header.h")
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].targets, ("main.o", "main.d"))
        self.assertEqual(
            rules[0].prerequisites,
            ("main.c", "include/my header.h"),
        )

if __name__ == "__main__":
    unittest.main()