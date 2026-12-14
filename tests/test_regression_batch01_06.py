import unittest
from strata.toolchains.depfile import parse_depfile

class TestDepfileWindowsPathRegression(unittest.TestCase):
    def test_windows_drive_colon_is_not_rule_separator(self):
        rules = parse_depfile(r"main.obj: C:\sdk\include\defs.h")
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].targets, ("main.obj",))
        self.assertEqual(rules[0].prerequisites, (r"C:\sdk\include\defs.h",))

if __name__ == "__main__":
    unittest.main()