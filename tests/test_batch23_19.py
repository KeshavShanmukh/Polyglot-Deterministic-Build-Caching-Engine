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
    def test_execution_stats_cache_hit_ratio(self):
        stats = ExecutionStats(4, 2, 2, 0, 0, 10.0, 5.0, 8.0, 100, 50); self.assertEqual(stats.cache_hit_ratio, 0.5)


if __name__ == "__main__":
    unittest.main()
