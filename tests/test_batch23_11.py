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
    def test_resource_spec_defaults(self):
        self.assertEqual(ResourceSpec(), ResourceSpec(cpu_slots=1, memory_mb=512, timeout_seconds=120.0))


if __name__ == "__main__":
    unittest.main()
