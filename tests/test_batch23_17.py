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
    def test_output_artifact_default_executable(self):
        d = Digest("sha256", "e" * 64, 2); self.assertFalse(OutputArtifact.from_dict({"rel_path": "out.txt", "digest": d.to_dict()}).executable)


if __name__ == "__main__":
    unittest.main()
