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
    def test_target_id_relative_package(self):
        self.assertEqual(TargetId.parse(":compile", "pkg").canonical, "//pkg:compile")


if __name__ == "__main__":
    unittest.main()
