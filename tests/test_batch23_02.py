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
    def test_digest_dictionary_fields(self):
        d = Digest("sha256", "b" * 64, 12); self.assertEqual(d.to_dict(), {"algorithm": "sha256", "hex_digest": "b" * 64, "size_bytes": 12})


if __name__ == "__main__":
    unittest.main()
