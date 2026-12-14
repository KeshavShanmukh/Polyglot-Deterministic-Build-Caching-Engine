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
    def test_action_result_serialization(self):
        d = Digest("sha256", "f" * 64, 5); result = ActionResult("key", "//:app", 0, (OutputArtifact("app.bin", d),), duration_ms=1.23456); restored = ActionResult.from_dict(result.to_dict()); self.assertEqual(restored.outputs, result.outputs); self.assertEqual(restored.duration_ms, 1.235); self.assertEqual(restored.cache_hit, CacheHitKind.ACTION_CACHE)


if __name__ == "__main__":
    unittest.main()
