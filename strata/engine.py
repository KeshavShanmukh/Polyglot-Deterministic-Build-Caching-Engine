"""High-level Strata BuildEngine orchestrating DSL, DAG, CAS, and Sandbox layers."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Iterable, Optional

from strata.cas.action_cache import ActionCache
from strata.cas.blob_store import BlobStore, FsckReport
from strata.cas.digest import StatCache
from strata.cas.gc import CasGarbageCollector, GcReport
from strata.core.config import EngineConfig
from strata.core.errors import ScheduleError
from strata.core.telemetry import BuildEvent, TelemetryCollector
from strata.core.types import ActionResult, BuildSummary, ExecutionStats, TargetId, TargetSpec
from strata.dag.graph import BuildGraph
from strata.dag.hasher import ActionKeyBuilder
from strata.dag.query import GraphQueryEngine
from strata.dag.scheduler import DagScheduler, SchedulerConfig
from strata.dsl.evaluator import load_workspace_targets
from strata.dsl.validator import validate_targets
from strata.sandbox.runner import SandboxRunner


class BuildEngine:
    """Coordinates deterministic graph evaluation, caching, and sandboxed execution."""

    def __init__(
        self,
        config: EngineConfig,
        *,
        telemetry: Optional[TelemetryCollector] = None,
    ) -> None:
        self.config = config
        self.telemetry = telemetry or TelemetryCollector()
        self.blob_store = BlobStore(
            config.cache_dir,
            compress=config.compress_blobs,
            use_hardlinks=config.use_hardlinks,
        )
        self.action_cache = ActionCache(config.cache_dir, self.blob_store)
        self.stat_cache = StatCache(config.cache_dir / "stat_index.json")
        self.key_builder = ActionKeyBuilder(config.workspace_root, self.stat_cache)
        self.sandbox_runner = SandboxRunner(
            workspace_root=config.workspace_root,
            sandbox_root=config.sandbox_root,
            blob_store=self.blob_store,
            strict_sandbox=config.strict_sandbox,
            verify_determinism=config.verify_determinism,
            keep_sandboxes=config.keep_sandboxes,
        )

    def load_graph(self, *, verify_sources_exist: bool = True) -> BuildGraph:
        """Load all BUILD.strata files, validate targets, and construct the DAG."""
        eval_res = load_workspace_targets(
            self.config.workspace_root,
            build_filename=self.config.build_filename,
        )
        validate_targets(
            eval_res.targets,
            self.config.workspace_root,
            verify_sources_exist=verify_sources_exist,
        )
        return BuildGraph(eval_res.targets)

    def resolve_target_patterns(self, graph: BuildGraph, patterns: Iterable[str]) -> list[str]:
        """Expand target patterns ('//...', '//pkg/...', '//pkg:name', ':name') into canonical IDs."""
        raw_list = list(patterns)
        if not raw_list:
            return sorted(graph.targets.keys())

        resolved: list[str] = []
        seen: set[str] = set()
        for pat in raw_list:
            text = pat.strip()
            if text in ("//...", "..."):
                matches = sorted(graph.targets.keys())
            elif text.startswith("//") and text.endswith("/..."):
                prefix = text[2:-4].strip("/")
                matches = sorted(
                    tid for tid, spec in graph.targets.items()
                    if spec.id.package == prefix or spec.id.package.startswith(f"{prefix}/")
                )
            else:
                canonical = TargetId.parse(text).canonical
                if canonical not in graph:
                    raise ScheduleError(f"Target '{canonical}' not found in workspace")
                matches = [canonical]

            if not matches:
                raise ScheduleError(f"Target pattern '{pat}' matched no targets")
            for m in matches:
                if m not in seen:
                    seen.add(m)
                    resolved.append(m)
        return resolved

    def build(
        self,
        targets: Iterable[str] = (),
        *,
        materialize_outputs: bool = True,
        trace_path: Optional[Path] = None,
    ) -> BuildSummary:
        """Execute a deterministic build for the requested target patterns."""
        full_graph = self.load_graph(verify_sources_exist=True)
        roots = self.resolve_target_patterns(full_graph, targets)
        sub_graph = full_graph.subgraph_for(roots)

        scheduler = DagScheduler(
            SchedulerConfig(
                max_workers=self.config.max_workers,
                max_memory_mb=self.config.max_memory_mb,
                keep_going=self.config.keep_going,
            ),
            telemetry=self.telemetry,
        )

        def execute_target(
            spec: TargetSpec,
            upstream_results: dict[str, ActionResult],
            worker_id: int,
        ) -> ActionResult:
            action_key, _ = self.key_builder.compute_key(spec, upstream_results)
            if spec.cacheable:
                cached = self.action_cache.lookup(action_key.hex_digest)
                if cached is not None:
                    return ActionResult(
                        action_key=cached.action_key,
                        target_id=cached.target_id,
                        exit_code=cached.exit_code,
                        outputs=cached.outputs,
                        stdout_digest=cached.stdout_digest,
                        stderr_digest=cached.stderr_digest,
                        duration_ms=0.0,
                        cache_hit=cached.cache_hit,
                        worker_id=worker_id,
                    )

            fresh = self.sandbox_runner.execute(
                spec=spec,
                action_key=action_key.hex_digest,
                upstream_results=upstream_results,
                worker_id=worker_id,
            )
            if spec.cacheable and fresh.exit_code == 0:
                self.action_cache.store(fresh)
            return fresh

        results, raw_stats, errors = scheduler.run(sub_graph, execute_target)
        self.stat_cache.flush()

        if materialize_outputs:
            for tid, res in results.items():
                spec = sub_graph.get(tid)
                pkg_out_dir = (
                    self.config.output_dir / spec.id.package
                    if spec.id.package
                    else self.config.output_dir
                )
                for art in res.outputs:
                    dest = (pkg_out_dir / art.rel_path).resolve()
                    self.blob_store.materialize(art.digest, dest, executable=art.executable, read_only=False)

        exported_trace: Optional[str] = None
        if trace_path is not None:
            exported_trace = str(self.telemetry.export_chrome_trace(trace_path))

        stats = ExecutionStats(
            total_targets=raw_stats.total_targets,
            executed_targets=raw_stats.executed_targets,
            cached_targets=raw_stats.cached_targets,
            failed_targets=raw_stats.failed_targets,
            skipped_targets=raw_stats.skipped_targets,
            wall_time_ms=raw_stats.wall_time_ms,
            critical_path_ms=raw_stats.critical_path_ms,
            total_cpu_ms=raw_stats.total_cpu_ms,
            bytes_read_from_cas=self.blob_store.bytes_read,
            bytes_written_to_cas=self.blob_store.bytes_written,
        )
        return BuildSummary(
            success=(len(errors) == 0),
            results=results,
            stats=stats,
            errors=tuple(errors),
            trace_path=exported_trace,
        )

    def query(self) -> GraphQueryEngine:
        """Return a GraphQueryEngine over the workspace build graph."""
        return GraphQueryEngine(self.load_graph(verify_sources_exist=False))

    def explain_keys(self, targets: Iterable[str] = ()) -> dict[str, str]:
        """Compute deterministic ActionKeys for targets that have no unbuilt outputs."""
        graph = self.load_graph(verify_sources_exist=True)
        roots = self.resolve_target_patterns(graph, targets)
        sub = graph.subgraph_for(roots)
        keys: dict[str, str] = {}
        # Compute structural static keys when no execution results exist
        for tid in sub.topological_order():
            spec = sub.get(tid)
            fake_upstream = {
                d.canonical: ActionResult(action_key=keys[d.canonical], target_id=d.canonical, exit_code=0, outputs=())
                for d in spec.deps
            }
            ak, _ = self.key_builder.compute_key(spec, fake_upstream)
            keys[tid] = ak.hex_digest
        return keys

    def gc(self, *, max_bytes: Optional[int] = None, dry_run: bool = False) -> GcReport:
        """Run CAS garbage collection and LRU action eviction."""
        collector = CasGarbageCollector(self.blob_store, self.action_cache)
        budget = self.config.max_cache_bytes if max_bytes is None else max_bytes
        return collector.collect(max_bytes=budget, dry_run=dry_run)

    def fsck(self, *, repair: bool = False) -> FsckReport:
        """Verify integrity of all blobs stored in local CAS."""
        return self.blob_store.fsck(repair=repair)

    def clean(self, *, include_cache: bool = False) -> None:
        """Clean materialized output directory and optionally the entire CAS."""
        if self.config.output_dir.exists():
            shutil.rmtree(self.config.output_dir, ignore_errors=True)
        if self.config.sandbox_root.exists():
            shutil.rmtree(self.config.sandbox_root, ignore_errors=True)
        if include_cache and self.config.cache_dir.exists():
            shutil.rmtree(self.config.cache_dir, ignore_errors=True)
            self.stat_cache.clear()

