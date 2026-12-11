"""Red-green Salsa-style incremental query database coordinator."""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any, Callable, Optional

from strata.query_db.dependency_tracker import ActiveQueryTracker
from strata.query_db.memo_table import MemoEntry, MemoTable
from strata.query_db.revision import Durability, Revision, RevisionTracker


@dataclass(frozen=True, slots=True)
class QueryStats:
    """Counters summarizing incremental query verification efficiency."""

    total_queries: int
    cache_hits: int
    green_verifications: int
    backdated_cutoffs: int
    recomputations: int
    input_updates: int
    durability_skips: int


QueryFn = Callable[["QueryDatabase", Any], Any]


class QueryDatabase:
    """Incremental demand-driven computation database with early cutoff."""

    def __init__(self) -> None:
        self._lock = RLock()
        self.revisions = RevisionTracker()
        self.tables = MemoTable()
        self.tracker = ActiveQueryTracker()
        self._query_fns: dict[str, QueryFn] = {}
        self._stats: dict[str, int] = {
            "total_queries": 0,
            "cache_hits": 0,
            "green_verifications": 0,
            "backdated_cutoffs": 0,
            "recomputations": 0,
            "input_updates": 0,
            "durability_skips": 0,
        }

    def define_input(self, table_name: str) -> None:
        """Register a named input table."""
        self.tables.register_input_table(table_name)

    def define_query(self, table_name: str, fn: QueryFn) -> None:
        """Register a pure derived query function."""
        with self._lock:
            self._query_fns[table_name] = fn
            self.tables.register_query_table(table_name)

    def set_input(
        self,
        table_name: str,
        key: object,
        value: Any,
        *,
        durability: Durability = Durability.LOW,
    ) -> bool:
        """Set or update an input value; bumps global revision only if value changed."""
        with self._lock:
            existing = self.tables.get_input(table_name, key)
            # Check change before bumping revision by probing candidate digest
            next_rev = Revision(self.revisions.current + 1)
            entry, changed = self.tables.set_input(
                table_name,
                key,
                value,
                revision=next_rev,
                durability=durability,
            )
            if changed:
                actual_rev = self.revisions.bump(durability)
                entry.changed_at = actual_rev
                self._stats["input_updates"] += 1
                return True
            if existing is not None:
                return False
            return False

    def get_input(self, table_name: str, key: object, *, default: Any = None) -> Any:
        """Read an input value and record a dependency edge on the active query."""
        entry = self.tables.get_input(table_name, key)
        if entry is None:
            self.tracker.record_dependency(
                table_name=table_name,
                key=key,
                is_input=True,
                changed_at=Revision(0),
                durability=Durability.LOW,
            )
            return default
        self.tracker.record_dependency(
            table_name=table_name,
            key=key,
            is_input=True,
            changed_at=entry.changed_at,
            durability=entry.durability,
        )
        return entry.value

    def query(self, table_name: str, key: object) -> Any:
        """Evaluate or verify a derived query at the current revision."""
        with self._lock:
            if table_name not in self._query_fns:
                raise KeyError(f"Unregistered derived query '{table_name}'")
            self._stats["total_queries"] += 1

        entry = self._resolve_entry(table_name, key)
        self.tracker.record_dependency(
            table_name=table_name,
            key=key,
            is_input=False,
            changed_at=entry.changed_at,
            durability=entry.durability,
        )
        return entry.value

    def _resolve_entry(self, table_name: str, key: object) -> MemoEntry:
        cur_rev = self.revisions.current
        memo = self.tables.get_memo(table_name, key)

        if memo is not None:
            if memo.verified_at == cur_rev:
                with self._lock:
                    self._stats["cache_hits"] += 1
                return memo

            # Fast path: skip checking dependencies if no input of >= memo.durability changed
            if self.revisions.last_changed_at(memo.durability) <= memo.verified_at:
                self.tables.mark_verified(table_name, key, cur_rev)
                with self._lock:
                    self._stats["durability_skips"] += 1
                    self._stats["green_verifications"] += 1
                return memo

            if not self._dependencies_changed(memo):
                self.tables.mark_verified(table_name, key, cur_rev)
                with self._lock:
                    self._stats["green_verifications"] += 1
                return memo

        return self._recompute(table_name, key, cur_rev)

    def _dependencies_changed(self, memo: MemoEntry) -> bool:
        """Verify every recorded dependency in order; short-circuit on first change."""
        for edge in memo.dependencies:
            if edge.is_input:
                inp = self.tables.get_input(edge.table_name, edge.key)
                actual_rev = inp.changed_at if inp is not None else Revision(0)
                if actual_rev > memo.verified_at:
                    return True
            else:
                dep_memo = self._resolve_entry(edge.table_name, edge.key)
                if dep_memo.changed_at > memo.verified_at:
                    return True
        return False

    def _recompute(self, table_name: str, key: object, cur_rev: Revision) -> MemoEntry:
        fn = self._query_fns[table_name]
        self.tracker.push(table_name, key)
        try:
            value = fn(self, key)
        finally:
            deps, min_durability = self.tracker.pop()

        entry, backdated = self.tables.store_memo(
            table_name,
            key,
            value=value,
            verified_at=cur_rev,
            durability=min_durability,
            dependencies=deps,
        )
        with self._lock:
            self._stats["recomputations"] += 1
            if backdated:
                self._stats["backdated_cutoffs"] += 1
        return entry

    def stats(self) -> QueryStats:
        with self._lock:
            return QueryStats(**self._stats)

    def reset_stats(self) -> None:
        with self._lock:
            for k in self._stats:
                self._stats[k] = 0
