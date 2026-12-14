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
    def test_digest_dictionary_roundtrip(self):
        d = Digest("sha256", "c" * 64, 123); self.assertEqual(Digest.from_dict(d.to_dict()), d)


if __name__ == "__main__":
    unittest.main()
