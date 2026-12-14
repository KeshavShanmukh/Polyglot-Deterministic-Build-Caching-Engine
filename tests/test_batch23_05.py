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
    def test_digest_rejects_invalid_hex_length(self):
        self.assertRaises(ValueError, Digest, "sha256", "abc", 1)


if __name__ == "__main__":
    unittest.main()
