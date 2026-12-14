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
    def test_digest_rejects_unsupported_algorithm(self):
        self.assertRaises(ValueError, Digest, "md5", "0" * 64, 1)


if __name__ == "__main__":
    unittest.main()
