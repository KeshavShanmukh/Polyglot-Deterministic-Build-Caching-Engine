"""Thread-local query stack tracking dependency edges and detecting cycles."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Optional

from strata.core.errors import StrataError
from strata.query_db.revision import DependencyEdge, Durability, Revision


class QueryCycleError(StrataError):
    """Raised when evaluating a derived query encounters a recursive cycle."""

    code = "E2101"

    def __init__(self, chain: list[tuple[str, object]]) -> None:
        self.chain = list(chain)
        formatted = " -> ".join(f"{tbl}({key!r})" for tbl, key in self.chain)
        super().__init__(
            f"Cyclic query evaluation detected: {formatted}",
            hint="Ensure derived build queries depend strictly on acyclic inputs or upstream targets.",
        )


@dataclass(slots=True)
class _ActiveFrame:
    table_name: str
    key: object
    edges: list[DependencyEdge] = field(default_factory=list)
    seen_targets: set[tuple[str, object, bool]] = field(default_factory=set)
    min_durability: Durability = Durability.HIGH

    def record(self, edge: DependencyEdge, durability: Durability) -> None:
        identity = (edge.table_name, edge.key, edge.is_input)
        if identity not in self.seen_targets:
            self.seen_targets.add(identity)
            self.edges.append(edge)
        if durability < self.min_durability:
            self.min_durability = durability


class ActiveQueryTracker:
    """Maintains per-thread active query frames during query evaluation."""

    def __init__(self) -> None:
        self._local = threading.local()

    def _stack(self) -> list[_ActiveFrame]:
        stack = getattr(self._local, "stack", None)
        if stack is None:
            stack = []
            self._local.stack = stack
        return stack

    def push(self, table_name: str, key: object) -> None:
        stack = self._stack()
        for idx, frame in enumerate(stack):
            if frame.table_name == table_name and frame.key == key:
                cycle = [(f.table_name, f.key) for f in stack[idx:]] + [(table_name, key)]
                raise QueryCycleError(cycle)
        stack.append(_ActiveFrame(table_name=table_name, key=key))

    def pop(self) -> tuple[tuple[DependencyEdge, ...], Durability]:
        stack = self._stack()
        if not stack:
            return (), Durability.HIGH
        frame = stack.pop()
        return tuple(frame.edges), frame.min_durability

    def record_dependency(
        self,
        *,
        table_name: str,
        key: object,
        is_input: bool,
        changed_at: Revision,
        durability: Durability,
    ) -> None:
        stack = self._stack()
        if not stack:
            return
        edge = DependencyEdge(
            table_name=table_name,
            key=key,
            is_input=is_input,
            changed_at=changed_at,
        )
        stack[-1].record(edge, durability)

    def current_depth(self) -> int:
        return len(self._stack())

    def current_frame_name(self) -> Optional[str]:
        stack = self._stack()
        return stack[-1].table_name if stack else None
