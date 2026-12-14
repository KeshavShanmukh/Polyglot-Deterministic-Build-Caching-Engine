import unittest

from strata.core.types import (
    ActionResult,
    CacheHitKind,
    Digest,
    ExecutionStats,
    OutputArtifact,
    PlatformInfo,
    ResourceSpec,
    TargetId,
)


class TestBatch23Regression(unittest.TestCase):
    def test_platform_info_fingerprint(self):
        self.assertEqual(PlatformInfo("windows", "x86_64", 64).fingerprint(), "windows-x86_64-64")


if __name__ == "__main__":
    unittest.main()
