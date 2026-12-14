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
    def test_digest_short_prefix(self):
        d = Digest("sha256", "a" * 64, 1); self.assertEqual(d.short, "a" * 12)


if __name__ == "__main__":
    unittest.main()
