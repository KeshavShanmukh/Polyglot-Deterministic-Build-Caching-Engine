"""Memoization and input storage tables with value-equality backdating."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from threading import RLock
from typing import Any, Optional

from strata.query_db.revision import DependencyEdge, Durability, Revision


def compute_value_digest(value: Any) -> str:
    """Compute a deterministic digest for value comparison during backdating."""
    try:
        serialized = json.dumps(value, sort_keys=True, default=_json_fallback, separators=(",", ":"))
    except TypeError:
        serialized = repr(value)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _json_fallback(obj: Any) -> Any:
    if hasattr(obj, "__dataclass_fields__"):
        return {k: getattr(obj, k) for k in obj.__dataclass_fields__}
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=repr)
    if isinstance(obj, bytes):
        return obj.hex()
    return repr(obj)


@dataclass(slots=True)
class InputEntry:
    """Stored input value with revision and durability metadata."""

    value: Any
    value_digest: str
    changed_at: Revision
    durability: Durability


@dataclass(slots=True)
class MemoEntry:
    """Memoized result of a derived query along with recorded dependencies."""

    value: Any
    value_digest: str
    verified_at: Revision
    changed_at: Revision
    durability: Durability
    dependencies: tuple[DependencyEdge, ...]


class MemoTable:
    """Thread-safe collection of named input tables and derived query memo tables."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._inputs: dict[str, dict[object, InputEntry]] = {}
        self._memos: dict[str, dict[object, MemoEntry]] = {}

    def register_input_table(self, name: str) -> None:
        with self._lock:
            self._inputs.setdefault(name, {})

    def register_query_table(self, name: str) -> None:
        with self._lock:
            self._memos.setdefault(name, {})

    def get_input(self, table: str, key: object) -> Optional[InputEntry]:
        with self._lock:
            return self._inputs.get(table, {}).get(key)

    def set_input(
        self,
        table: str,
        key: object,
        value: Any,
        *,
        revision: Revision,
        durability: Durability,
    ) -> tuple[InputEntry, bool]:
        """Store or update an input entry; returns (entry, did_change)."""
        digest = compute_value_digest(value)
        with self._lock:
            tbl = self._inputs.setdefault(table, {})
            existing = tbl.get(key)
            if existing is not None and existing.value_digest == digest and existing.durability == durability:
                return existing, False
            entry = InputEntry(
                value=value,
                value_digest=digest,
                changed_at=revision,
                durability=durability,
            )
            tbl[key] = entry
            return entry, True

    def remove_input(self, table: str, key: object) -> bool:
        with self._lock:
            tbl = self._inputs.get(table)
            if tbl is not None and key in tbl:
                del tbl[key]
                return True
            return False

    def list_input_keys(self, table: str) -> list[object]:
        with self._lock:
            return list(self._inputs.get(table, {}).keys())

    def get_memo(self, table: str, key: object) -> Optional[MemoEntry]:
        with self._lock:
            return self._memos.get(table, {}).get(key)

    def store_memo(
        self,
        table: str,
        key: object,
        *,
        value: Any,
        verified_at: Revision,
        durability: Durability,
        dependencies: tuple[DependencyEdge, ...],
    ) -> tuple[MemoEntry, bool]:
        """Store a recomputed memo entry, backdating changed_at when output is unchanged."""
        digest = compute_value_digest(value)
        with self._lock:
            tbl = self._memos.setdefault(table, {})
            old = tbl.get(key)
            if old is not None and old.value_digest == digest:
                # Early-cutoff backdate: value identical, preserve older changed_at
                updated = MemoEntry(
                    value=value,
                    value_digest=digest,
                    verified_at=verified_at,
                    changed_at=old.changed_at,
                    durability=durability,
                    dependencies=dependencies,
                )
                tbl[key] = updated
                return updated, True

            entry = MemoEntry(
                value=value,
                value_digest=digest,
                verified_at=verified_at,
                changed_at=verified_at,
                durability=durability,
                dependencies=dependencies,
            )
            tbl[key] = entry
            return entry, False

    def mark_verified(self, table: str, key: object, verified_at: Revision) -> None:
        with self._lock:
            entry = self._memos.get(table, {}).get(key)
            if entry is not None:
                entry.verified_at = verified_at

    def clear_memos(self, table: Optional[str] = None) -> int:
        with self._lock:
            if table is not None:
                tbl = self._memos.get(table)
                if tbl is None:
                    return 0
                count = len(tbl)
                tbl.clear()
                return count
            total = sum(len(t) for t in self._memos.values())
            for tbl in self._memos.values():
                tbl.clear()
            return total

    def all_inputs(self) -> dict[str, dict[object, InputEntry]]:
        with self._lock:
            return {name: dict(entries) for name, entries in self._inputs.items()}

    def all_memos(self) -> dict[str, dict[object, MemoEntry]]:
        with self._lock:
            return {name: dict(entries) for name, entries in self._memos.items()}
