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
    def test_target_id_whitespace_normalization(self):
        self.assertEqual(TargetId.parse("  //app:build  ").canonical, "//app:build")


if __name__ == "__main__":
    unittest.main()
