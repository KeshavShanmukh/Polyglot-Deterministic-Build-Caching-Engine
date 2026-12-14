"""Directed Acyclic Graph (DAG) representation, cycle detection, and topological analysis."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional

from strata.core.errors import GraphCycleError, ScheduleError
from strata.core.types import TargetSpec


@dataclass(frozen=True, slots=True)
class GraphMetrics:
    """Structural metrics for a build DAG."""

    node_count: int
    edge_count: int
    root_count: int
    leaf_count: int
    longest_chain_length: int
    critical_path: tuple[str, ...]


class BuildGraph:
    """Directed acyclic dependency graph over evaluated TargetSpec nodes."""

    def __init__(self, targets: Mapping[str, TargetSpec]) -> None:
        self._targets: dict[str, TargetSpec] = dict(targets)
        # deps[u] = targets that u depends on (must run BEFORE u)
        self._deps: dict[str, set[str]] = {tid: set() for tid in self._targets}
        # rdeps[v] = targets that depend on v (run AFTER v)
        self._rdeps: dict[str, set[str]] = {tid: set() for tid in self._targets}

        for tid, spec in self._targets.items():
            for dep in spec.deps:
                dep_id = dep.canonical
                if dep_id not in self._targets:
                    raise ScheduleError(f"Target '{tid}' references missing dependency '{dep_id}'")
                self._deps[tid].add(dep_id)
                self._rdeps[dep_id].add(tid)

        self._verify_acyclic()

    @property
    def targets(self) -> Mapping[str, TargetSpec]:
        return self._targets

    def __len__(self) -> int:
        return len(self._targets)

    def __contains__(self, target_id: str) -> bool:
        return target_id in self._targets

    def get(self, target_id: str) -> TargetSpec:
        return self._targets[target_id]

    def direct_deps(self, target_id: str) -> tuple[str, ...]:
        return tuple(sorted(self._deps[target_id]))

    def direct_rdeps(self, target_id: str) -> tuple[str, ...]:
        return tuple(sorted(self._rdeps[target_id]))

    def _verify_acyclic(self) -> None:
        """Detect cycles using iterative 3-color DFS and extract the exact cycle."""
        WHITE, GRAY, BLACK = 0, 1, 2
        color: dict[str, int] = {tid: WHITE for tid in self._targets}

        for root in sorted(self._targets):
            if color[root] != WHITE:
                continue

            # Keep the active DFS path and each node's position in it.
            # Explicit iterator frames avoid Python's recursion limit.
            path: list[str] = [root]
            positions: dict[str, int] = {root: 0}
            color[root] = GRAY
            frames: list[tuple[str, object]] = [
                (root, iter(sorted(self._deps[root])))
            ]

            while frames:
                node, dependencies = frames[-1]

                try:
                    dep = next(dependencies)
                except StopIteration:
                    frames.pop()
                    color[node] = BLACK
                    path.pop()
                    positions.pop(node)
                    continue

                state = color[dep]

                if state == GRAY:
                    cycle = [*path[positions[dep]:], dep]
                    raise GraphCycleError(cycle)

                if state == WHITE:
                    color[dep] = GRAY
                    positions[dep] = len(path)
                    path.append(dep)
                    frames.append(
                        (dep, iter(sorted(self._deps[dep])))
                    )

    def subgraph_for(self, roots: Iterable[str]) -> BuildGraph:
        """Return a minimal induced BuildGraph containing roots and all transitive deps."""
        selected: set[str] = set()
        queue = deque(roots)
        while queue:
            cur = queue.popleft()
            if cur not in self._targets:
                raise ScheduleError(f"Requested target '{cur}' not found in workspace")
            if cur in selected:
                continue
            selected.add(cur)
            for dep in self._deps[cur]:
                if dep not in selected:
                    queue.append(dep)
        return BuildGraph({tid: self._targets[tid] for tid in selected})

    def topological_order(self) -> list[str]:
        """Return a deterministic topological order (dependencies before dependents)."""
        in_degree = {tid: len(self._deps[tid]) for tid in self._targets}
        ready = sorted(tid for tid, deg in in_degree.items() if deg == 0)
        order: list[str] = []

        while ready:
            # Deterministic lexical tie-break
            node = ready.pop(0)
            order.append(node)
            for dependent in sorted(self._rdeps[node]):
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    ready.append(dependent)
            ready.sort()

        if len(order) != len(self._targets):
            raise ScheduleError("Topological sort failed due to unexpected cycle")
        return order

    def bottom_levels(self, weights: Optional[Mapping[str, float]] = None) -> dict[str, float]:
        """Compute critical-path bottom-level priority (longest path to any sink)."""
        order = self.topological_order()
        levels: dict[str, float] = {}
        for tid in reversed(order):
            w = weights.get(tid, 1.0) if weights else 1.0
            downstream = self._rdeps[tid]
            if not downstream:
                levels[tid] = w
            else:
                levels[tid] = w + max(levels[dep] for dep in downstream)
        return levels

    def critical_path(self, weights: Optional[Mapping[str, float]] = None) -> tuple[str, ...]:
        """Return the longest weighted dependency chain (dependencies -> sink)."""
        if not self._targets:
            return ()
        order = self.topological_order()
        dist: dict[str, float] = {}
        pred: dict[str, Optional[str]] = {}
        for tid in order:
            w = weights.get(tid, 1.0) if weights else 1.0
            deps = self._deps[tid]
            if not deps:
                dist[tid] = w
                pred[tid] = None
            else:
                best_dep = max(sorted(deps), key=lambda d: dist[d])
                dist[tid] = dist[best_dep] + w
                pred[tid] = best_dep

        end_node = max(sorted(self._targets), key=lambda t: dist[t])
        chain: list[str] = []
        cur: Optional[str] = end_node
        while cur is not None:
            chain.append(cur)
            cur = pred[cur]
        chain.reverse()
        return tuple(chain)

    def metrics(self) -> GraphMetrics:
        edge_count = sum(len(d) for d in self._deps.values())
        roots = sum(1 for d in self._deps.values() if not d)
        leaves = sum(1 for r in self._rdeps.values() if not r)
        cp = self.critical_path()
        return GraphMetrics(
            node_count=len(self._targets),
            edge_count=edge_count,
            root_count=roots,
            leaf_count=leaves,
            longest_chain_length=len(cp),
            critical_path=cp,
        )

