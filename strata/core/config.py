"""Workspace discovery and persistent local engine configuration."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

DEFAULT_BUILD_FILENAME = "BUILD.strata"
ROOT_MARKER_FILES = ("strata.root", ".strata.json")


@dataclass(frozen=True, slots=True)
class EngineConfig:
    """Runtime configuration governing scheduling, CAS storage, and sandboxing."""

    workspace_root: Path
    cache_dir: Path
    output_dir: Path
    sandbox_root: Path
    max_workers: int = 4
    max_memory_mb: int = 4096
    max_cache_bytes: int = 2 * 1024 * 1024 * 1024  # 2 GiB
    compress_blobs: bool = True
    keep_going: bool = False
    strict_sandbox: bool = True
    verify_determinism: bool = False
    keep_sandboxes: bool = False
    use_hardlinks: bool = True
    build_filename: str = DEFAULT_BUILD_FILENAME

    @classmethod
    def discover(
        cls,
        start_dir: Optional[Path] = None,
        *,
        max_workers: Optional[int] = None,
        keep_going: bool = False,
        strict_sandbox: bool = True,
        verify_determinism: bool = False,
        keep_sandboxes: bool = False,
    ) -> EngineConfig:
        """Locate workspace root and merge optional .strata.json overrides."""
        origin = (start_dir or Path.cwd()).resolve()
        workspace_root = find_workspace_root(origin)

        raw_cfg: dict[str, object] = {}
        cfg_file = workspace_root / ".strata.json"
        if cfg_file.is_file():
            try:
                loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw_cfg = loaded
            except (OSError, json.JSONDecodeError):
                raw_cfg = {}

        state_root = Path(str(raw_cfg.get("state_dir", workspace_root / ".strata")))
        if not state_root.is_absolute():
            state_root = (workspace_root / state_root).resolve()

        out_root = Path(str(raw_cfg.get("output_dir", workspace_root / "strata-out")))
        if not out_root.is_absolute():
            out_root = (workspace_root / out_root).resolve()

        cpu_count = os.cpu_count() or 2
        resolved_workers = max_workers or int(raw_cfg.get("max_workers", max(1, cpu_count)))

        return cls(
            workspace_root=workspace_root,
            cache_dir=state_root / "cas",
            output_dir=out_root,
            sandbox_root=state_root / "sandboxes",
            max_workers=max(1, resolved_workers),
            max_memory_mb=int(raw_cfg.get("max_memory_mb", 4096)),
            max_cache_bytes=int(raw_cfg.get("max_cache_bytes", 2 * 1024 * 1024 * 1024)),
            compress_blobs=bool(raw_cfg.get("compress_blobs", True)),
            keep_going=keep_going,
            strict_sandbox=bool(raw_cfg.get("strict_sandbox", strict_sandbox)),
            verify_determinism=verify_determinism,
            keep_sandboxes=keep_sandboxes,
            use_hardlinks=bool(raw_cfg.get("use_hardlinks", True)),
            build_filename=str(raw_cfg.get("build_filename", DEFAULT_BUILD_FILENAME)),
        )


def find_workspace_root(start: Path) -> Path:
    """Walk upward from start to locate workspace root marker, or return start."""
    current = start.resolve()
    for candidate in (current, *current.parents):
        for marker in ROOT_MARKER_FILES:
            if (candidate / marker).exists():
                return candidate
        if (candidate / DEFAULT_BUILD_FILENAME).is_file():
            # Keep climbing only if a parent also has a root marker; otherwise
            # remember highest directory with BUILD.strata? No: stop at marker or highest.
            pass
    for candidate in (current, *current.parents):
        if (candidate / DEFAULT_BUILD_FILENAME).is_file():
            return candidate
    return current

