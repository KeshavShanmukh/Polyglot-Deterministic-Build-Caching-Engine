"""Isolated sandbox directory staging and input/output path management."""

from __future__ import annotations

import os
import shutil
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from strata.cas.blob_store import BlobStore
from strata.cas.digest import hash_file
from strata.core.errors import SandboxViolationError
from strata.core.types import ActionResult, Digest, TargetSpec


@dataclass(slots=True)
class SandboxWorkspace:
    """Represents a materialized, isolated execution directory for one action."""

    root_dir: Path
    work_dir: Path
    home_dir: Path
    tmp_dir: Path
    staged_input_digests: dict[str, Digest]
    expected_outputs: tuple[str, ...]

    def cleanup(self) -> None:
        """Remove the sandbox directory tree safely, clearing read-only attributes."""
        if not self.root_dir.exists():
            return
        shutil.rmtree(self.root_dir, onerror=_handle_remove_readonly)


def stage_action_sandbox(
    *,
    sandbox_base: Path,
    workspace_root: Path,
    spec: TargetSpec,
    action_key: str,
    upstream_results: Mapping[str, ActionResult],
    blob_store: BlobStore,
) -> SandboxWorkspace:
    """Create a fresh hermetic sandbox and stage only declared inputs and upstream outputs."""
    sandbox_id = f"{action_key[:12]}-{uuid.uuid4().hex[:8]}"
    root_dir = (sandbox_base / sandbox_id).resolve()
    work_dir = root_dir / "work"
    home_dir = root_dir / "home"
    tmp_dir = root_dir / "tmp"

    work_dir.mkdir(parents=True, exist_ok=True)
    home_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    staged_digests: dict[str, Digest] = {}
    pkg_dir = workspace_root / spec.id.package if spec.id.package else workspace_root

    # 1. Stage declared sources and tools as read-only inputs
    for rel in (*spec.srcs, *spec.tools):
        src_path = (pkg_dir / rel).resolve()
        if not src_path.is_file():
            raise SandboxViolationError(f"Declared input '{rel}' missing for target '{spec.id.canonical}'")
        dest_path = _safe_join(work_dir, rel)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest_path)
        _set_readonly(dest_path)
        rel_posix = dest_path.relative_to(work_dir).as_posix()
        staged_digests[rel_posix] = hash_file(dest_path)

    # 2. Stage upstream dependency artifacts from CAS
    for dep in spec.deps:
        dep_key = dep.canonical
        dep_res = upstream_results.get(dep_key)
        if dep_res is None:
            raise SandboxViolationError(f"Missing upstream result '{dep_key}' for target '{spec.id.canonical}'")
        for art in dep_res.outputs:
            if dep.package and dep.package != spec.id.package:
                rel_dest = f"{dep.package}/{art.rel_path}"
            else:
                rel_dest = art.rel_path
            dest_path = _safe_join(work_dir, rel_dest)
            blob_store.materialize(art.digest, dest_path, executable=art.executable, read_only=True)
            rel_posix = dest_path.relative_to(work_dir).as_posix()
            staged_digests[rel_posix] = art.digest

    # 3. Pre-create parent directories for declared outputs
    for out_rel in spec.outs:
        out_path = _safe_join(work_dir, out_rel)
        out_path.parent.mkdir(parents=True, exist_ok=True)

    return SandboxWorkspace(
        root_dir=root_dir,
        work_dir=work_dir,
        home_dir=home_dir,
        tmp_dir=tmp_dir,
        staged_input_digests=staged_digests,
        expected_outputs=spec.outs,
    )


def _safe_join(base: Path, rel: str) -> Path:
    clean = rel.replace("\\", "/").lstrip("/")
    target = (base / clean).resolve()
    if not target.is_relative_to(base.resolve()):
        raise SandboxViolationError(f"Path '{rel}' escapes sandbox boundary '{base}'")
    return target


def _set_readonly(path: Path) -> None:
    try:
        if os.name == "nt":
            os.chmod(path, stat.S_IREAD)
        else:
            os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except OSError:
        pass


def _handle_remove_readonly(func: object, path: str, exc_info: object) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    if callable(func):
        func(path)

