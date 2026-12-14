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
    def test_target_id_rejects_empty_relative_name(self):
        self.assertRaises(ValueError, TargetId.parse, ":")


if __name__ == "__main__":
    unittest.main()
