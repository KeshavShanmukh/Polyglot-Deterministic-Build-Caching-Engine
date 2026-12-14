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
    def test_execution_stats_empty_cache_hit_ratio(self):
        stats = ExecutionStats(0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0, 0); self.assertEqual(stats.cache_hit_ratio, 0.0)


if __name__ == "__main__":
    unittest.main()
