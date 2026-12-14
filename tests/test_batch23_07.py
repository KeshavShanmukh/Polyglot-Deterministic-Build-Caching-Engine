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
    def test_target_id_package_path_default_name(self):
        self.assertEqual(TargetId.parse("//tools/compiler").canonical, "//tools/compiler:compiler")


if __name__ == "__main__":
    unittest.main()
