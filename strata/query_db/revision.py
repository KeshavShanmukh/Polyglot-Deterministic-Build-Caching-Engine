"""Revision numbers and durability tiers for incremental query verification."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from threading import RLock
from typing import NewType

Revision = NewType("Revision", int)


class Durability(IntEnum):
    """Expected frequency of change for an input or derived query."""

    LOW = 0     # Frequently edited source files or BUILD.strata packages
    MEDIUM = 1  # Package-level configuration, environment overrides
    HIGH = 2    # Host platform, toolchain descriptors, engine config


@dataclass(frozen=True, slots=True)
class DependencyEdge:
    """Recorded dependency from a derived query onto an input or another query."""

    table_name: str
    key: object
    is_input: bool
    changed_at: Revision


class RevisionTracker:
    """Thread-safe monotonic revision counter with per-durability change tracking."""

    def __init__(self, initial: int = 1) -> None:
        if initial < 1:
            raise ValueError("Initial revision must be >= 1")
        self._lock = RLock()
        self._current = initial
        self._last_changed: dict[Durability, int] = {
            Durability.LOW: initial,
            Durability.MEDIUM: initial,
            Durability.HIGH: initial,
        }

    @property
    def current(self) -> Revision:
        with self._lock:
            return Revision(self._current)

    def bump(self, durability: Durability) -> Revision:
        """Advance the global revision and mark durability levels <= durability as changed."""
        with self._lock:
            self._current += 1
            rev = self._current
            for tier in Durability:
                if tier <= durability:
                    self._last_changed[tier] = rev
            return Revision(rev)

    def last_changed_at(self, durability: Durability) -> Revision:
        """Return the latest revision in which any input with >= durability changed."""
        with self._lock:
            return Revision(self._last_changed[durability])

    def snapshot_state(self) -> dict[str, object]:
        with self._lock:
            return {
                "current": self._current,
                "last_changed": {tier.name: rev for tier, rev in self._last_changed.items()},
            }

    def restore_state(self, state: dict[str, object]) -> None:
        with self._lock:
            self._current = int(state["current"])
            raw_lc = state.get("last_changed", {})
            if isinstance(raw_lc, dict):
                for tier in Durability:
                    if tier.name in raw_lc:
                        self._last_changed[tier] = int(raw_lc[tier.name])
