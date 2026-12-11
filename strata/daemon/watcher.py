"""Deterministic snapshot-based filesystem watcher with debouncing."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

_DEFAULT_IGNORED = frozenset({".git", ".strata", "strata-out", "__pycache__", "node_modules", ".venv", "venv"})


@dataclass(frozen=True, slots=True)
class FileChangeSet:
    """Delta detected between two workspace filesystem snapshots."""

    added: tuple[str, ...]
    modified: tuple[str, ...]
    removed: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.modified or self.removed)

    @property
    def all_changed(self) -> tuple[str, ...]:
        return tuple(sorted({*self.added, *self.modified, *self.removed}))

    @property
    def affects_build_files(self) -> bool:
        return any(p.endswith(".strata") or p.endswith(".strata.json") for p in self.all_changed)


class WorkspaceWatcher:
    """Polls workspace mtime_ns + size snapshots to detect incremental edits."""

    def __init__(self, workspace_root: Path, *, ignored_dirs: frozenset[str] = _DEFAULT_IGNORED) -> None:
        self.workspace_root = workspace_root.resolve()
        self.ignored_dirs = ignored_dirs
        self._snapshot: dict[str, tuple[int, int]] = self._take_snapshot()

    def poll(self) -> FileChangeSet:
        """Compare current disk state against previous snapshot and return changes."""
        current = self._take_snapshot()
        prev = self._snapshot

        added = tuple(sorted(p for p in current if p not in prev))
        removed = tuple(sorted(p for p in prev if p not in current))
        modified = tuple(sorted(p for p in current if p in prev and current[p] != prev[p]))

        self._snapshot = current
        return FileChangeSet(added=added, modified=modified, removed=removed)

    def watch_loop(
        self,
        on_change: Callable[[FileChangeSet], None],
        *,
        poll_interval_s: float = 0.25,
        debounce_s: float = 0.15,
        stop_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Run a debounced watch loop invoking on_change whenever files settle."""
        pending: Optional[FileChangeSet] = None
        last_change_ns = 0

        while True:
            if stop_check is not None and stop_check():
                break
            delta = self.poll()
            now_ns = time.monotonic_ns()
            if not delta.is_empty:
                pending = _merge_changes(pending, delta)
                last_change_ns = now_ns
            elif pending is not None and (now_ns - last_change_ns) >= int(debounce_s * 1_000_000_000):
                on_change(pending)
                pending = None
            time.sleep(poll_interval_s)

    def _take_snapshot(self) -> dict[str, tuple[int, int]]:
        snap: dict[str, tuple[int, int]] = {}
        for dirpath, dirnames, filenames in os.walk(self.workspace_root):
            dirnames[:] = sorted(d for d in dirnames if d not in self.ignored_dirs and not d.startswith(".strata"))
            base = Path(dirpath)
            for fname in filenames:
                fpath = base / fname
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                rel = fpath.relative_to(self.workspace_root).as_posix()
                snap[rel] = (st.st_mtime_ns, st.st_size)
        return snap


def _merge_changes(first: Optional[FileChangeSet], second: FileChangeSet) -> FileChangeSet:
    if first is None:
        return second
    added = tuple(sorted(set(first.added) | set(second.added)))
    modified = tuple(sorted(set(first.modified) | set(second.modified)))
    removed = tuple(sorted(set(first.removed) | set(second.removed)))
    return FileChangeSet(added=added, modified=modified, removed=removed)

