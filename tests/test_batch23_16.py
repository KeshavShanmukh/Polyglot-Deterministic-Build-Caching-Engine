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
    def test_output_artifact_serialization_roundtrip(self):
        d = Digest("sha256", "d" * 64, 7); item = OutputArtifact("bin/app", d, True); self.assertEqual(OutputArtifact.from_dict(item.to_dict()), item)


if __name__ == "__main__":
    unittest.main()
