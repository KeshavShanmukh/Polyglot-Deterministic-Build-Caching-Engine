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
    def test_resource_spec_rejects_zero_cpu(self):
        self.assertRaises(ValueError, ResourceSpec, cpu_slots=0)


if __name__ == "__main__":
    unittest.main()
