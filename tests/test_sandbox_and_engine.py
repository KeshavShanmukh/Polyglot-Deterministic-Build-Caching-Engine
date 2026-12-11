"""Integration tests for Sandboxing Execution Runner, Determinism Verifier, and BuildEngine."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from strata.cli.main import main as cli_main
from strata.core.config import EngineConfig
from strata.core.errors import ExecutionError, SandboxViolationError
from strata.core.types import CacheHitKind
from strata.engine import BuildEngine


class TestSandboxAndEngineIntegration(unittest.TestCase):
    def test_sandbox_strips_ambient_env_and_sets_deterministic_vars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "strata.root").write_text("", encoding="utf-8")
            (ws / "probe.py").write_text(
                """
import json, os, sys
from pathlib import Path

payload = {
    "sandbox": os.environ.get("STRATA_SANDBOX"),
    "lc_all": os.environ.get("LC_ALL"),
    "tz": os.environ.get("TZ"),
    "secret": os.environ.get("STRATA_TEST_SECRET"),
}
Path(sys.argv[1]).write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
""",
                encoding="utf-8",
            )
            (ws / "BUILD.strata").write_text(
                """
target "env_check" {
  srcs = ["probe.py"],
  outs = ["env.json"],
  cmd = ["python", "probe.py", "env.json"],
}
""",
                encoding="utf-8",
            )
            os.environ["STRATA_TEST_SECRET"] = "should_not_leak"
            try:
                cfg = EngineConfig.discover(ws)
                summary = BuildEngine(cfg).build()
                self.assertTrue(summary.success)
                out_text = (cfg.output_dir / "env.json").read_text(encoding="utf-8")
                self.assertIn('"secret": null', out_text)
                self.assertIn('"sandbox": "1"', out_text)
                self.assertIn('"tz": "UTC"', out_text)
            finally:
                os.environ.pop("STRATA_TEST_SECRET", None)

    def test_strict_sandbox_rejects_undeclared_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "strata.root").write_text("", encoding="utf-8")
            (ws / "BUILD.strata").write_text(
                """
target "leaky" {
  outs = ["declared.txt"],
  cmd = ["python", "-c", "open('declared.txt','w').write('a'); open('extra.txt','w').write('b')"],
}
""",
                encoding="utf-8",
            )
            cfg = EngineConfig.discover(ws, strict_sandbox=True)
            summary = BuildEngine(cfg).build()
            self.assertFalse(summary.success)
            self.assertIn("undeclared file", summary.errors[0])

    def test_determinism_verifier_catches_nondeterministic_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "strata.root").write_text("", encoding="utf-8")
            (ws / "BUILD.strata").write_text(
                """
target "nondet" {
  outs = ["rand.txt"],
  cmd = ["python", "-c", "import uuid; open('rand.txt','w').write(str(uuid.uuid4()))"],
}
""",
                encoding="utf-8",
            )
            cfg = EngineConfig.discover(ws, verify_determinism=True)
            summary = BuildEngine(cfg).build()
            self.assertFalse(summary.success)
            self.assertIn("Non-deterministic output", summary.errors[0])

    def test_timeout_kills_slow_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "strata.root").write_text("", encoding="utf-8")
            (ws / "BUILD.strata").write_text(
                """
target "slow" {
  outs = ["never.txt"],
  cmd = ["python", "-c", "import time; time.sleep(5)"],
  resources = {timeout_seconds: 0.25},
}
""",
                encoding="utf-8",
            )
            cfg = EngineConfig.discover(ws)
            summary = BuildEngine(cfg).build()
            self.assertFalse(summary.success)
            self.assertIn("timed out", summary.errors[0])

    def test_incremental_rebuild_and_early_cutoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "strata.root").write_text("", encoding="utf-8")
            (ws / "input.txt").write_text("hello", encoding="utf-8")
            (ws / "step1.py").write_text(
                """
from pathlib import Path
# Normalizes whitespace/case so cosmetic edits produce identical intermediate output!
text = Path("input.txt").read_text(encoding="utf-8").strip().lower()
Path("mid.txt").write_text(text, encoding="utf-8")
""",
                encoding="utf-8",
            )
            (ws / "step2.py").write_text(
                """
from pathlib import Path
Path("final.txt").write_text(Path("mid.txt").read_text(encoding="utf-8").upper(), encoding="utf-8")
""",
                encoding="utf-8",
            )
            (ws / "BUILD.strata").write_text(
                """
target "step1" {
  srcs = ["input.txt", "step1.py"],
  outs = ["mid.txt"],
  cmd = ["python", "step1.py"],
}

target "step2" {
  srcs = ["step2.py"],
  deps = [":step1"],
  outs = ["final.txt"],
  cmd = ["python", "step2.py"],
}
""",
                encoding="utf-8",
            )

            cfg = EngineConfig.discover(ws)
            engine = BuildEngine(cfg)

            # 1. Cold build: both targets execute
            cold = engine.build()
            self.assertTrue(cold.success)
            self.assertEqual(cold.stats.executed_targets, 2)
            self.assertEqual(cold.stats.cached_targets, 0)
            self.assertEqual((cfg.output_dir / "final.txt").read_text(encoding="utf-8"), "HELLO")

            # 2. Warm rebuild: 100% cache hit
            warm = engine.build()
            self.assertTrue(warm.success)
            self.assertEqual(warm.stats.executed_targets, 0)
            self.assertEqual(warm.stats.cached_targets, 2)

            # 3. Cosmetic edit ("  HELLO  "): step1 re-executes, but produces identical mid.txt -> step2 hits cache!
            (ws / "input.txt").write_text("  HELLO  ", encoding="utf-8")
            cutoff = engine.build()
            self.assertTrue(cutoff.success)
            self.assertEqual(cutoff.results["//:step1"].cache_hit, CacheHitKind.MISS)
            self.assertEqual(cutoff.results["//:step2"].cache_hit, CacheHitKind.ACTION_CACHE)

    def test_polyglot_example_and_cli_trace(self) -> None:
        if shutil.which("node") is None:
            self.skipTest("Node.js not installed")

        repo_example = Path(__file__).resolve().parent.parent / "examples" / "polyglot"
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "polyglot"
            shutil.copytree(repo_example, ws)
            trace_file = Path(tmp) / "trace.json"

            rc1 = cli_main(["-C", str(ws), "build", "--verify-determinism", "--trace", str(trace_file), "-q"])
            self.assertEqual(rc1, 0)
            self.assertTrue(trace_file.is_file())
            self.assertTrue((ws / "strata-out" / "bundle" / "release_manifest.json").is_file())

            # Second run hits cache via CLI
            rc2 = cli_main(["-C", str(ws), "build", "-q"])
            self.assertEqual(rc2, 0)
            self.assertEqual(cli_main(["-C", str(ws), "cache", "fsck"]), 0)


if __name__ == "__main__":
    unittest.main()

