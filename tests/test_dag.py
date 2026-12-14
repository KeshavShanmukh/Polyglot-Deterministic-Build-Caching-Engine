"""Unit tests for the DAG builder, cycle detector, critical-path scheduler, and query engine."""

from __future__ import annotations

import threading
import time
import unittest

from strata.core.errors import GraphCycleError
from strata.core.types import ActionResult, CacheHitKind, ResourceSpec, TargetId, TargetSpec
from strata.dag.graph import BuildGraph
from strata.dag.query import GraphQueryEngine
from strata.dag.scheduler import DagScheduler, SchedulerConfig


def _make_target(
    label: str,
    deps: tuple[str, ...] = (),
    *,
    cpu_slots: int = 1,
    exclusive_lock: str | None = None,
) -> TargetSpec:
    tid = TargetId.parse(label)
    return TargetSpec(
        id=tid,
        rule_name="test_rule",
        srcs=(),
        outs=(f"{tid.name}.out",),
        deps=tuple(TargetId.parse(d) for d in deps),
        command=("python", "-c", "pass"),
        resources=ResourceSpec(cpu_slots=cpu_slots, exclusive_lock=exclusive_lock),
    )


class TestDagAndScheduler(unittest.TestCase):
    def test_cycle_detection_reports_exact_cycle(self) -> None:
        targets = {
            "//a:one": _make_target("//a:one", ("//a:two",)),
            "//a:two": _make_target("//a:two", ("//a:three",)),
            "//a:three": _make_target("//a:three", ("//a:one",)),
        }
        with self.assertRaises(GraphCycleError) as ctx:
            BuildGraph(targets)
        self.assertEqual(ctx.exception.cycle[0], ctx.exception.cycle[-1])
        self.assertGreaterEqual(len(ctx.exception.cycle), 4)

    def test_deep_acyclic_graph_exceeds_recursion_limit(self) -> None:
        node_ids = [f"//:node-{i:04d}" for i in range(1500)]
        targets = {
            tid: _make_target(
                tid,
                (node_ids[i + 1],) if i + 1 < len(node_ids) else (),
            )
            for i, tid in enumerate(node_ids)
        }

        graph = BuildGraph(targets)

        self.assertEqual(len(graph), 1500)

    def test_deep_cycle_exceeds_recursion_limit(self) -> None:
        node_ids = [f"//:node-{i:04d}" for i in range(1500)]
        targets = {
            tid: _make_target(
                tid,
                (node_ids[i + 1],) if i + 1 < len(node_ids) else (node_ids[0],),
            )
            for i, tid in enumerate(node_ids)
        }

        with self.assertRaises(GraphCycleError) as ctx:
            BuildGraph(targets)

        self.assertEqual(ctx.exception.cycle[0], ctx.exception.cycle[-1])
        self.assertEqual(len(ctx.exception.cycle), 1501)

    def test_critical_path_and_query_engine(self) -> None:
        targets = {
            "//:a": _make_target("//:a"),
            "//:b": _make_target("//:b", ("//:a",)),
            "//:c": _make_target("//:c", ("//:b",)),
            "//:d": _make_target("//:d", ("//:a",)),
            "//:final": _make_target("//:final", ("//:c", "//:d")),
        }
        graph = BuildGraph(targets)
        self.assertEqual(graph.critical_path(), ("//:a", "//:b", "//:c", "//:final"))

        q = GraphQueryEngine(graph)
        self.assertEqual(q.deps("//:final"), ["//:a", "//:b", "//:c", "//:d"])
        self.assertEqual(q.rdeps("//:a"), ["//:b", "//:c", "//:d", "//:final"])
        self.assertEqual(q.somepath("//:final", "//:a"), ["//:final", "//:d", "//:a"])
        self.assertEqual(len(q.allpaths("//:final", "//:a")), 2)
        dot = q.to_dot()
        self.assertIn("digraph StrataBuildGraph", dot)
        self.assertIn("crimson", dot)

    def test_parallel_scheduler_respects_deps_and_exclusive_locks(self) -> None:
        targets = {
            "//:root": _make_target("//:root"),
            "//:left": _make_target("//:left", ("//:root",), exclusive_lock="linker"),
            "//:right": _make_target("//:right", ("//:root",), exclusive_lock="linker"),
            "//:join": _make_target("//:join", ("//:left", "//:right")),
        }
        graph = BuildGraph(targets)
        order_log: list[str] = []
        active_lock_count = 0
        max_concurrent_locked = 0
        guard = threading.Lock()

        def run_target(spec: TargetSpec, upstream: dict[str, ActionResult], wid: int) -> ActionResult:
            nonlocal active_lock_count, max_concurrent_locked
            tid = spec.id.canonical
            for d in spec.deps:
                self.assertIn(d.canonical, upstream)

            with guard:
                if spec.resources.exclusive_lock:
                    active_lock_count += 1
                    max_concurrent_locked = max(max_concurrent_locked, active_lock_count)
            time.sleep(0.02)
            with guard:
                if spec.resources.exclusive_lock:
                    active_lock_count -= 1
                order_log.append(tid)

            return ActionResult(
                action_key="k_" + spec.id.name,
                target_id=tid,
                exit_code=0,
                outputs=(),
                duration_ms=20.0,
                cache_hit=CacheHitKind.MISS,
                worker_id=wid,
            )

        scheduler = DagScheduler(SchedulerConfig(max_workers=4))
        results, stats, errors = scheduler.run(graph, run_target)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 4)
        self.assertEqual(stats.executed_targets, 4)
        self.assertEqual(max_concurrent_locked, 1)
        self.assertEqual(order_log[0], "//:root")
        self.assertEqual(order_log[-1], "//:join")

    def test_scheduler_keep_going_continues_independent_branches(self) -> None:
        targets = {
            "//:bad": _make_target("//:bad"),
            "//:blocked": _make_target("//:blocked", ("//:bad",)),
            "//:good": _make_target("//:good"),
        }
        graph = BuildGraph(targets)

        def run_target(spec: TargetSpec, upstream: dict[str, ActionResult], wid: int) -> ActionResult:
            if spec.id.name == "bad":
                raise RuntimeError("boom")
            return ActionResult(
                action_key="k",
                target_id=spec.id.canonical,
                exit_code=0,
                outputs=(),
                cache_hit=CacheHitKind.MISS,
                worker_id=wid,
            )

        scheduler = DagScheduler(SchedulerConfig(max_workers=2, keep_going=True))
        results, stats, errors = scheduler.run(graph, run_target)
        self.assertIn("//:good", results)
        self.assertNotIn("//:blocked", results)
        self.assertEqual(stats.failed_targets, 1)
        self.assertEqual(stats.skipped_targets, 1)
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()

