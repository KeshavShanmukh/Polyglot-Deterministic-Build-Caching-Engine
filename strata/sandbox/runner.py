"""Sandboxed subprocess execution runner with timeout and determinism checking."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Mapping

from strata.cas.blob_store import BlobStore
from strata.core.errors import ExecutionError, SandboxViolationError
from strata.core.types import ActionResult, CacheHitKind, TargetSpec
from strata.sandbox.env import build_sandbox_env, resolve_executable
from strata.sandbox.staging import SandboxWorkspace, stage_action_sandbox
from strata.sandbox.verifier import verify_and_collect_outputs


class SandboxRunner:
    """Executes build actions inside isolated, sanitized sandboxes."""

    def __init__(
        self,
        *,
        workspace_root: Path,
        sandbox_root: Path,
        blob_store: BlobStore,
        strict_sandbox: bool = True,
        verify_determinism: bool = False,
        keep_sandboxes: bool = False,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.sandbox_root = sandbox_root.resolve()
        self.blob_store = blob_store
        self.strict_sandbox = strict_sandbox
        self.verify_determinism = verify_determinism
        self.keep_sandboxes = keep_sandboxes
        self.sandbox_root.mkdir(parents=True, exist_ok=True)

    def execute(
        self,
        *,
        spec: TargetSpec,
        action_key: str,
        upstream_results: Mapping[str, ActionResult],
        worker_id: int = 0,
    ) -> ActionResult:
        """Stage sandbox, execute command, verify hermeticity, and store outputs in CAS."""
        if not spec.command:
            # Pure aggregation / phony target (depends on deps only)
            return ActionResult(
                action_key=action_key,
                target_id=spec.id.canonical,
                exit_code=0,
                outputs=(),
                duration_ms=0.0,
                cache_hit=CacheHitKind.MISS,
                worker_id=worker_id,
            )

        first = self._run_once(
            spec=spec,
            action_key=action_key,
            upstream_results=upstream_results,
            worker_id=worker_id,
        )

        if self.verify_determinism and spec.deterministic and first.exit_code == 0 and first.outputs:
            second = self._run_once(
                spec=spec,
                action_key=action_key,
                upstream_results=upstream_results,
                worker_id=worker_id,
            )
            first_map = {a.rel_path: a.digest.hex_digest for a in first.outputs}
            second_map = {a.rel_path: a.digest.hex_digest for a in second.outputs}
            if first_map != second_map:
                mismatched = [
                    k for k in sorted(first_map) if first_map.get(k) != second_map.get(k)
                ]
                raise SandboxViolationError(
                    f"Non-deterministic output detected for '{spec.id.canonical}' in: {', '.join(mismatched)}",
                    hint="Ensure the action does not embed timestamps, PIDs, random values, or absolute sandbox paths.",
                )

        return first

    def _run_once(
        self,
        *,
        spec: TargetSpec,
        action_key: str,
        upstream_results: Mapping[str, ActionResult],
        worker_id: int,
    ) -> ActionResult:
        sandbox: SandboxWorkspace | None = None
        start_ns = time.perf_counter_ns()
        try:
            sandbox = stage_action_sandbox(
                sandbox_base=self.sandbox_root,
                workspace_root=self.workspace_root,
                spec=spec,
                action_key=action_key,
                upstream_results=upstream_results,
                blob_store=self.blob_store,
            )
            env = build_sandbox_env(sandbox_root=sandbox.root_dir, extra_env=spec.env)
            resolved_cmd = [resolve_executable(spec.command[0], sandbox.work_dir), *spec.command[1:]]

            exit_code, stdout_bytes, stderr_bytes, timed_out = self._spawn_and_wait(
                cmd=resolved_cmd,
                cwd=sandbox.work_dir,
                env=env,
                timeout=spec.resources.timeout_seconds,
            )
            duration_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
            stdout_digest = self.blob_store.put_bytes(stdout_bytes) if stdout_bytes else None
            stderr_digest = self.blob_store.put_bytes(stderr_bytes) if stderr_bytes else None

            if timed_out:
                raise ExecutionError(
                    f"Action '{spec.id.canonical}' timed out after {spec.resources.timeout_seconds}s",
                    target=spec.id.canonical,
                    exit_code=exit_code,
                    stdout=stdout_bytes.decode("utf-8", errors="replace"),
                    stderr=stderr_bytes.decode("utf-8", errors="replace"),
                    timed_out=True,
                )

            if exit_code != 0:
                stderr_txt = stderr_bytes.decode("utf-8", errors="replace").strip()
                stdout_txt = stdout_bytes.decode("utf-8", errors="replace").strip()
                detail = stderr_txt or stdout_txt or "(no output)"
                raise ExecutionError(
                    f"Action '{spec.id.canonical}' failed (exit {exit_code}): {detail}",
                    target=spec.id.canonical,
                    exit_code=exit_code,
                    stdout=stdout_txt,
                    stderr=stderr_txt,
                )

            audit = verify_and_collect_outputs(
                spec=spec,
                sandbox=sandbox,
                blob_store=self.blob_store,
                strict=self.strict_sandbox,
            )
            return ActionResult(
                action_key=action_key,
                target_id=spec.id.canonical,
                exit_code=0,
                outputs=audit.outputs,
                stdout_digest=stdout_digest,
                stderr_digest=stderr_digest,
                duration_ms=duration_ms,
                cache_hit=CacheHitKind.MISS,
                sandbox_dir=str(sandbox.root_dir) if self.keep_sandboxes else "",
                worker_id=worker_id,
            )
        finally:
            if sandbox is not None and not self.keep_sandboxes:
                sandbox.cleanup()

    @staticmethod
    def _spawn_and_wait(
        *,
        cmd: list[str],
        cwd: Path,
        env: dict[str, str],
        timeout: float,
    ) -> tuple[int, bytes, bytes, bool]:
        kwargs: dict[str, object] = {
            "cwd": str(cwd),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
        }
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True

        proc = subprocess.Popen(cmd, **kwargs)  # type: ignore[arg-type]
        try:
            stdout_b, stderr_b = proc.communicate(timeout=timeout)
            return proc.returncode, stdout_b or b"", stderr_b or b"", False
        except subprocess.TimeoutExpired:
            proc.kill()
            _terminate_process_tree(proc)
            try:
                stdout_b, stderr_b = proc.communicate(timeout=2.0)
            except subprocess.TimeoutExpired:
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                proc.wait(timeout=1.0)
                stdout_b, stderr_b = b"", b""
            return -1, stdout_b or b"", stderr_b or b"", True


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()

