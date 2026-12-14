"""Graph query engine: deps, rdeps, paths, critical path, and Graphviz DOT export."""

from __future__ import annotations

from collections import deque
from typing import Optional

from strata.core.errors import ScheduleError
from strata.dag.graph import BuildGraph


class GraphQueryEngine:
    """Provides structural inspection and path queries over a BuildGraph."""

    def __init__(self, graph: BuildGraph) -> None:
        self.graph = graph

    def deps(self, target_id: str, *, depth: Optional[int] = None) -> list[str]:
        """Return transitive (or depth-bounded) dependencies of target_id."""
        self._require(target_id)
        return self._bfs(target_id, forward=True, max_depth=depth)

    def rdeps(self, target_id: str, *, depth: Optional[int] = None) -> list[str]:
        """Return transitive (or depth-bounded) reverse-dependents of target_id."""
        self._require(target_id)
        return self._bfs(target_id, forward=False, max_depth=depth)

    def somepath(self, source: str, destination: str) -> list[str]:
        """Find a shortest dependency path from source to destination (source -> ... -> destination)."""
        self._require(source)
        self._require(destination)
        if source == destination:
            return [source]

        parent: dict[str, Optional[str]] = {source: None}
        queue = deque([source])
        while queue:
            cur = queue.popleft()
            for dep in self.graph.direct_deps(cur):
                if dep not in parent:
                    parent[dep] = cur
                    if dep == destination:
                        return self._reconstruct(parent, destination)
                    queue.append(dep)
        return []

    def allpaths(self, source: str, destination: str, *, max_paths: int = 128) -> list[list[str]]:
        """Enumerate dependency paths from source to destination up to max_paths."""
        self._require(source)
        self._require(destination)
        if max_paths < 0:
            raise ValueError("max_paths must be >= 0")
        if max_paths == 0:
            return []

        paths: list[list[str]] = []
        stack: list[tuple[str, list[str]]] = [(source, [source])]

        while stack and len(paths) < max_paths:
            cur, trail = stack.pop()
            if cur == destination:
                paths.append(trail)
                continue

            neighbors = self.graph.direct_deps(cur)
            for dep in reversed(neighbors):
                stack.append((dep, [*trail, dep]))

        return paths

    def to_dot(self, *, highlight_critical_path: bool = True) -> str:
        """Render the dependency graph in Graphviz DOT format."""
        cp_nodes: set[str] = set()
        cp_edges: set[tuple[str, str]] = set()
        if highlight_critical_path:
            cp = self.graph.critical_path()
            cp_nodes.update(cp)
            for idx in range(1, len(cp)):
                # cp is ordered dependency -> dependent
                cp_edges.add((cp[idx], cp[idx - 1]))

        lines = [
            "digraph StrataBuildGraph {",
            '  rankdir="LR";',
            '  node [shape="box", fontname="monospace"];',
        ]
        for tid in sorted(self.graph.targets):
            spec = self.graph.get(tid)
            attrs = [f'label="{tid}\\n[{spec.rule_name}]"']
            if tid in cp_nodes:
                attrs.append('color="crimson"')
                attrs.append('penwidth="2.0"')
            lines.append(f'  "{tid}" [{", ".join(attrs)}];')

        for tid in sorted(self.graph.targets):
            for dep in self.graph.direct_deps(tid):
                edge_attr = ' [color="crimson", penwidth="2.0"]' if (tid, dep) in cp_edges else ""
                lines.append(f'  "{tid}" -> "{dep}"{edge_attr};')

        lines.append("}")
        return "\n".join(lines) + "\n"

    def _require(self, target_id: str) -> None:
        if target_id not in self.graph:
            raise ScheduleError(f"Unknown target '{target_id}' in graph query")

    def _bfs(self, start: str, *, forward: bool, max_depth: Optional[int]) -> list[str]:
        visited: set[str] = {start}
        result: list[str] = []
        queue: deque[tuple[str, int]] = deque([(start, 0)])
        while queue:
            cur, dist = queue.popleft()
            if max_depth is not None and dist >= max_depth:
                continue
            neighbors = self.graph.direct_deps(cur) if forward else self.graph.direct_rdeps(cur)
            for nxt in neighbors:
                if nxt not in visited:
                    visited.add(nxt)
                    result.append(nxt)
                    queue.append((nxt, dist + 1))
        return sorted(result)

    @staticmethod
    def _reconstruct(parent: dict[str, Optional[str]], end: str) -> list[str]:
        path: list[str] = []
        cur: Optional[str] = end
        while cur is not None:
            path.append(cur)
            cur = parent[cur]
        path.reverse()
        return path

