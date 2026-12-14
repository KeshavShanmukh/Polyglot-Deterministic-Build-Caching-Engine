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
    def test_resource_spec_rejects_low_memory(self):
        self.assertRaises(ValueError, ResourceSpec, memory_mb=15)


if __name__ == "__main__":
    unittest.main()
