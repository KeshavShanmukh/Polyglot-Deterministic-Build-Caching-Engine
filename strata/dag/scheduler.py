"""Priority-aware parallel DAG scheduler with resource admission control."""

from __future__ import annotations

import heapq
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Callable, Optional

from strata.core.errors import ScheduleError
from strata.core.telemetry import TelemetryCollector
from strata.core.types import ActionResult, CacheHitKind, ExecutionStats, TargetSpec
from strata.dag.graph import BuildGraph


@dataclass(frozen=True, slots=True)
class SchedulerConfig:
    """Concurrency and resource bounds for DAG execution."""

    max_workers: int = 4
    max_memory_mb: int = 4096
    keep_going: bool = False


class DagScheduler:
    """Executes a BuildGraph concurrently using critical-path priority scheduling."""

    def __init__(
        self,
        config: SchedulerConfig,
        telemetry: Optional[TelemetryCollector] = None,
    ) -> None:
        self.config = config
        self.telemetry = telemetry or TelemetryCollector()

    def run(
        self,
        graph: BuildGraph,
        executor_fn: Callable[[TargetSpec, dict[str, ActionResult], int], ActionResult],
        *,
        weights: Optional[dict[str, float]] = None,
    ) -> tuple[dict[str, ActionResult], ExecutionStats, list[str]]:
        """Execute all nodes in topological compliance with resource constraints."""
        start_ns = time.perf_counter_ns()
        total = len(graph)
        if total == 0:
            stats = ExecutionStats(0, 0, 0, 0, 0, 0.0, 0.0, 0.0, 0, 0)
            return {}, stats, []

        priorities = graph.bottom_levels(weights=weights)
        in_degree: dict[str, int] = {
            tid: len(graph.direct_deps(tid)) for tid in graph.targets
        }

        # Min-heap keyed by (-priority, target_id) so highest bottom-level runs first
        ready_heap: list[tuple[float, str]] = []
        for tid, deg in in_degree.items():
            if deg == 0:
                heapq.heappush(ready_heap, (-priorities[tid], tid))

        results: dict[str, ActionResult] = {}
        errors: list[str] = []
        failed_targets: set[str] = set()
        blocked_targets: set[str] = set()

        in_flight: dict[Future[ActionResult], tuple[str, int, int, Optional[str]]] = {}
        used_cpu = 0
        used_mem = 0
        active_locks: set[str] = set()
        worker_counter = 0
        worker_lock = threading.Lock()
        halted = False

        def next_worker_id() -> int:
            nonlocal worker_counter
            with worker_lock:
                worker_counter += 1
                return worker_counter

        def can_admit(spec: TargetSpec) -> bool:
            res = spec.resources
            if res.cpu_slots > self.config.max_workers:
                # Allow oversized cpu_slots only when scheduler is completely idle
                cpu_ok = used_cpu == 0
            else:
                cpu_ok = used_cpu + res.cpu_slots <= self.config.max_workers

            if res.memory_mb > self.config.max_memory_mb:
                mem_ok = used_mem == 0
            else:
                mem_ok = used_mem + res.memory_mb <= self.config.max_memory_mb

            lock_ok = res.exclusive_lock is None or res.exclusive_lock not in active_locks
            return cpu_ok and mem_ok and lock_ok

        def mark_dependents_blocked(root_fail: str) -> None:
            stack = list(graph.direct_rdeps(root_fail))
            while stack:
                dep_tid = stack.pop()
                if dep_tid in blocked_targets or dep_tid in failed_targets:
                    continue
                blocked_targets.add(dep_tid)
                stack.extend(graph.direct_rdeps(dep_tid))

        with ThreadPoolExecutor(max_workers=self.config.max_workers, thread_name_prefix="strata-worker") as pool:
            while ready_heap or in_flight:
                deferred: list[tuple[float, str]] = []
                while ready_heap and not halted:
                    prio_neg, tid = heapq.heappop(ready_heap)
                    if tid in blocked_targets:
                        continue
                    spec = graph.get(tid)
                    if can_admit(spec):
                        res = spec.resources
                        used_cpu += min(res.cpu_slots, self.config.max_workers)
                        used_mem += min(res.memory_mb, self.config.max_memory_mb)
                        if res.exclusive_lock:
                            active_locks.add(res.exclusive_lock)

                        dep_snapshot = {d.canonical: results[d.canonical] for d in spec.deps}
                        wid = next_worker_id()
                        fut = pool.submit(self._run_one, spec, dep_snapshot, wid, executor_fn)
                        in_flight[fut] = (
                            tid,
                            min(res.cpu_slots, self.config.max_workers),
                            min(res.memory_mb, self.config.max_memory_mb),
                            res.exclusive_lock,
                        )
                    else:
                        deferred.append((prio_neg, tid))

                for item in deferred:
                    heapq.heappush(ready_heap, item)

                if not in_flight:
                    if ready_heap and not halted:
                        raise ScheduleError("Scheduler stalled: ready targets cannot be admitted within resource bounds")
                    break

                done, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                for fut in done:
                    tid, cpu_rel, mem_rel, lock_name = in_flight.pop(fut)
                    used_cpu -= cpu_rel
                    used_mem -= mem_rel
                    if lock_name:
                        active_locks.discard(lock_name)

                    try:
                        res = fut.result()
                    except Exception as exc:
                        failed_targets.add(tid)
                        errors.append(f"{tid}: {exc}")
                        self.telemetry.emit("target_failed", tid, str(exc))
                        mark_dependents_blocked(tid)
                        if not self.config.keep_going:
                            halted = True
                        continue

                    if res.exit_code != 0:
                        failed_targets.add(tid)
                        errors.append(f"{tid}: exited with code {res.exit_code}")
                        self.telemetry.emit("target_failed", tid, f"exit code {res.exit_code}")
                        mark_dependents_blocked(tid)
                        if not self.config.keep_going:
                            halted = True
                        continue

                    results[tid] = res
                    if not halted:
                        for dependent in graph.direct_rdeps(tid):
                            if dependent in blocked_targets:
                                continue
                            in_degree[dependent] -= 1
                            if in_degree[dependent] == 0:
                                heapq.heappush(ready_heap, (-priorities[dependent], dependent))

        wall_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
        cached_count = sum(1 for r in results.values() if r.cache_hit != CacheHitKind.MISS)
        executed_count = len(results) - cached_count
        total_cpu_ms = sum(r.duration_ms for r in results.values() if r.cache_hit == CacheHitKind.MISS)
        skipped_count = total - len(results) - len(failed_targets)

        actual_durations = {tid: res.duration_ms for tid, res in results.items()}
        cp_chain = graph.critical_path(weights=actual_durations) if not failed_targets else ()
        cp_ms = sum(actual_durations.get(tid, 0.0) for tid in cp_chain)

        stats = ExecutionStats(
            total_targets=total,
            executed_targets=executed_count,
            cached_targets=cached_count,
            failed_targets=len(failed_targets),
            skipped_targets=max(0, skipped_count),
            wall_time_ms=round(wall_ms, 3),
            critical_path_ms=round(cp_ms, 3),
            total_cpu_ms=round(total_cpu_ms, 3),
            bytes_read_from_cas=0,
            bytes_written_to_cas=0,
        )
        return results, stats, errors

    def _run_one(
        self,
        spec: TargetSpec,
        dep_snapshot: dict[str, ActionResult],
        worker_id: int,
        executor_fn: Callable[[TargetSpec, dict[str, ActionResult], int], ActionResult],
    ) -> ActionResult:
        start_us = self.telemetry.elapsed_us()
        tid = spec.id.canonical
        self.telemetry.emit("target_started", tid, "Running action", worker_id=worker_id)
        res = executor_fn(spec, dep_snapshot, worker_id)
        end_us = self.telemetry.elapsed_us()
        self.telemetry.record_span(
            name=tid,
            category=f"cache:{res.cache_hit.value}",
            start_us=start_us,
            end_us=end_us,
            worker_id=worker_id,
            args={
                "rule": spec.rule_name,
                "cache_hit": res.cache_hit.value,
                "duration_ms": round(res.duration_ms, 3),
            },
        )
        self.telemetry.emit(
            "target_finished",
            tid,
            "Cached" if res.cache_hit != CacheHitKind.MISS else "Executed",
            worker_id=worker_id,
            duration_ms=res.duration_ms,
            cache_hit=res.cache_hit.value,
        )
        return res

