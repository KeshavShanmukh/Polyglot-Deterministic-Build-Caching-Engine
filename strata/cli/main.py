"""CLI entrypoint for Strata (`strata build`, `query`, `graph`, `cache`, `fmt`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from strata import __version__
from strata.core.config import EngineConfig
from strata.core.errors import StrataError
from strata.core.telemetry import BuildEvent, TelemetryCollector
from strata.dsl.formatter import format_module
from strata.dsl.parser import parse_source
from strata.engine import BuildEngine


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="strata",
        description="Strata: Polyglot Deterministic Build & Caching Engine",
    )
    parser.add_argument("--version", action="version", version=f"strata {__version__}")
    parser.add_argument("-C", "--workspace", type=Path, default=None, help="Workspace directory")

    sub = parser.add_subparsers(dest="command", required=True)

    # strata build
    p_build = sub.add_parser("build", help="Build one or more targets")
    p_build.add_argument("targets", nargs="*", help="Target labels or patterns (default: //...")
    p_build.add_argument("-j", "--jobs", type=int, default=None, help="Max concurrent workers")
    p_build.add_argument("-k", "--keep-going", action="store_true", help="Continue building independent targets after failure")
    p_build.add_argument("--no-strict", action="store_true", help="Allow undeclared sandbox files")
    p_build.add_argument("--verify-determinism", action="store_true", help="Execute each miss twice to verify bit-for-bit determinism")
    p_build.add_argument("--keep-sandboxes", action="store_true", help="Preserve sandbox directories after execution")
    p_build.add_argument("--trace", type=Path, default=None, help="Write Chrome Trace JSON timeline to path")
    p_build.add_argument("--html-report", type=Path, default=None, help="Write offline HTML/SVG flamegraph report")
    p_build.add_argument("--json", action="store_true", help="Emit JSON build summary")
    p_build.add_argument("-q", "--quiet", action="store_true", help="Suppress per-target progress lines")

    # strata query
    p_query = sub.add_parser("query", help="Inspect dependency graph relationships")
    p_query.add_argument("expr", choices=("deps", "rdeps", "somepath", "allpaths", "critical-path", "metrics", "targets"), help="Query operation")
    p_query.add_argument("args", nargs="*", help="Target argument(s) for query")
    p_query.add_argument("--depth", type=int, default=None, help="Max traversal depth for deps/rdeps")

    # strata graph
    p_graph = sub.add_parser("graph", help="Export dependency graph in Graphviz DOT format")
    p_graph.add_argument("-o", "--output", type=Path, default=None, help="Write DOT output to file")
    p_graph.add_argument("--no-critical-path", action="store_true", help="Do not highlight critical path")

    # strata cache
    p_cache = sub.add_parser("cache", help="Inspect or maintain local Content-Addressable Storage")
    cache_sub = p_cache.add_subparsers(dest="cache_cmd", required=True)
    cache_sub.add_parser("status", help="Show CAS blob and action cache statistics")
    p_gc = cache_sub.add_parser("gc", help="Run garbage collection / LRU eviction")
    p_gc.add_argument("--max-bytes", type=int, default=None, help="Override cache size budget in bytes")
    p_gc.add_argument("--dry-run", action="store_true", help="Report reclaimable bytes without deleting")
    p_fsck = cache_sub.add_parser("fsck", help="Verify SHA-256 integrity of all cached blobs")
    p_fsck.add_argument("--repair", action="store_true", help="Delete corrupt blobs")

    # strata clean
    p_clean = sub.add_parser("clean", help="Remove build outputs and sandboxes")
    p_clean.add_argument("--all", action="store_true", help="Also wipe CAS and Action Cache")

    # strata fmt
    p_fmt = sub.add_parser("fmt", help="Format BUILD.strata files canonically")
    p_fmt.add_argument("files", nargs="+", type=Path, help="BUILD.strata files to format")
    p_fmt.add_argument("--check", action="store_true", help="Exit non-zero if any file needs formatting")

    # strata lsp
    sub.add_parser("lsp", help="Run BUILD.strata JSON-RPC Language Server on stdio")

    # strata watch
    p_watch = sub.add_parser("watch", help="Watch workspace and incrementally rebuild targets")
    p_watch.add_argument("targets", nargs="*", help="Target labels or patterns (default: //...")
    p_watch.add_argument("--interval", type=float, default=0.3, help="Poll interval in seconds")

    # strata pack
    p_pack = sub.add_parser("pack", help="Build targets and package outputs into a reproducible archive")
    p_pack.add_argument("targets", nargs="*", help="Target labels or patterns (default: //...")
    p_pack.add_argument("-o", "--output", type=Path, required=True, help="Output archive path (.tar.gz or .zip)")
    p_pack.add_argument("--format", choices=("tar.gz", "zip"), default="tar.gz", help="Archive format")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "fmt":
            return _cmd_fmt(args.files, check=args.check)

        config = EngineConfig.discover(
            args.workspace,
            max_workers=getattr(args, "jobs", None),
            keep_going=getattr(args, "keep_going", False),
            strict_sandbox=not getattr(args, "no_strict", False),
            verify_determinism=getattr(args, "verify_determinism", False),
            keep_sandboxes=getattr(args, "keep_sandboxes", False),
        )

        if args.command == "build":
            return _cmd_build(config, args)
        if args.command == "query":
            return _cmd_query(BuildEngine(config), args)
        if args.command == "graph":
            return _cmd_graph(BuildEngine(config), args)
        if args.command == "cache":
            return _cmd_cache(BuildEngine(config), args)
        if args.command == "clean":
            BuildEngine(config).clean(include_cache=args.all)
            print("Cleaned build outputs" + (" and local CAS cache." if args.all else "."))
            return 0
        if args.command == "lsp":
            from strata.lsp.server import StrataLanguageServer

            return StrataLanguageServer(config.workspace_root).serve_forever()
        if args.command == "watch":
            return _cmd_watch(config, args)
        if args.command == "pack":
            return _cmd_pack(config, args)

    except StrataError as exc:
        print(exc.format_diagnostic(), file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


def _cmd_build(config: EngineConfig, args: argparse.Namespace) -> int:
    def on_event(ev: BuildEvent) -> None:
        if args.quiet or args.json:
            return
        if ev.kind == "target_finished":
            tag = "CACHE" if ev.cache_hit != "miss" else f"EXEC ({ev.duration_ms:.1f}ms)"
            print(f"[w{ev.worker_id}] {tag:<18} {ev.target_id}")
        elif ev.kind == "target_failed":
            print(f"[FAIL] {ev.target_id}: {ev.message}", file=sys.stderr)

    engine = BuildEngine(config, telemetry=TelemetryCollector(listener=on_event))
    summary = engine.build(args.targets, trace_path=args.trace)
    st = summary.stats

    if getattr(args, "html_report", None) is not None:
        from strata.reporting.html_report import generate_html_report

        graph = engine.load_graph(verify_sources_exist=False)
        generate_html_report(
            summary=summary,
            graph=graph,
            trace_events=engine.telemetry.trace_events(),
            output_path=args.html_report,
        )

    if args.json:
        payload = {
            "success": summary.success,
            "stats": {
                "total_targets": st.total_targets,
                "executed_targets": st.executed_targets,
                "cached_targets": st.cached_targets,
                "failed_targets": st.failed_targets,
                "skipped_targets": st.skipped_targets,
                "wall_time_ms": st.wall_time_ms,
                "critical_path_ms": st.critical_path_ms,
                "total_cpu_ms": st.total_cpu_ms,
                "cache_hit_ratio": round(st.cache_hit_ratio, 4),
            },
            "errors": list(summary.errors),
            "trace_path": summary.trace_path,
        }
        print(json.dumps(payload, indent=2))
    else:
        status = "SUCCESS" if summary.success else "FAILED"
        print(
            f"\nBuild {status}: {st.total_targets} targets "
            f"({st.executed_targets} executed, {st.cached_targets} cached, {st.failed_targets} failed) "
            f"in {st.wall_time_ms:.1f}ms (critical path {st.critical_path_ms:.1f}ms)"
        )
        if summary.trace_path:
            print(f"Trace written to {summary.trace_path}")

    return 0 if summary.success else 1


def _cmd_query(engine: BuildEngine, args: argparse.Namespace) -> int:
    q = engine.query()
    op = args.expr
    qargs = args.args

    if op == "targets":
        for tid in sorted(q.graph.targets):
            print(tid)
        return 0
    if op == "metrics":
        m = q.graph.metrics()
        print(json.dumps({
            "node_count": m.node_count,
            "edge_count": m.edge_count,
            "root_count": m.root_count,
            "leaf_count": m.leaf_count,
            "longest_chain_length": m.longest_chain_length,
            "critical_path": list(m.critical_path),
        }, indent=2))
        return 0
    if op == "critical-path":
        for tid in q.graph.critical_path():
            print(tid)
        return 0
    if op in ("deps", "rdeps"):
        if len(qargs) != 1:
            raise ValueError(f"Query '{op}' expects exactly 1 target argument")
        items = q.deps(qargs[0], depth=args.depth) if op == "deps" else q.rdeps(qargs[0], depth=args.depth)
        for item in items:
            print(item)
        return 0
    if op in ("somepath", "allpaths"):
        if len(qargs) != 2:
            raise ValueError(f"Query '{op}' expects 2 target arguments (source destination)")
        if op == "somepath":
            path = q.somepath(qargs[0], qargs[1])
            print(" -> ".join(path) if path else "(no path)")
        else:
            paths = q.allpaths(qargs[0], qargs[1])
            for p in paths:
                print(" -> ".join(p))
        return 0
    return 1


def _cmd_graph(engine: BuildEngine, args: argparse.Namespace) -> int:
    dot = engine.query().to_dot(highlight_critical_path=not args.no_critical_path)
    if args.output:
        args.output.write_text(dot, encoding="utf-8")
        print(f"Graphviz DOT written to {args.output}")
    else:
        print(dot, end="")
    return 0


def _cmd_cache(engine: BuildEngine, args: argparse.Namespace) -> int:
    if args.cache_cmd == "status":
        rep = engine.fsck(repair=False)
        actions = engine.action_cache.count()
        print(
            f"CAS dir: {engine.config.cache_dir}\n"
            f"Blobs: {rep.total_blobs} ({rep.total_bytes_on_disk} bytes on disk)\n"
            f"Cached actions: {actions}\n"
            f"Corrupt blobs: {len(rep.corrupt_blobs)}"
        )
        return 0
    if args.cache_cmd == "gc":
        rep = engine.gc(max_bytes=args.max_bytes, dry_run=args.dry_run)
        prefix = "[DRY RUN] " if rep.dry_run else ""
        print(
            f"{prefix}GC complete: reclaimed {rep.bytes_reclaimed} bytes "
            f"({rep.blobs_removed} blobs, {rep.actions_removed} actions, {rep.temp_files_removed} temp files). "
            f"Remaining: {rep.bytes_after} bytes."
        )
        return 0
    if args.cache_cmd == "fsck":
        rep = engine.fsck(repair=args.repair)
        print(f"Checked {rep.total_blobs} blobs: {rep.valid_blobs} valid, {len(rep.corrupt_blobs)} corrupt.")
        return 0 if not rep.corrupt_blobs or args.repair else 1
    return 1


def _cmd_fmt(files: list[Path], *, check: bool) -> int:
    dirty = 0
    for f in files:
        src = f.read_text(encoding="utf-8")
        formatted = format_module(parse_source(src, str(f)))
        if src != formatted:
            dirty += 1
            if check:
                print(f"Would reformat: {f}")
            else:
                f.write_text(formatted, encoding="utf-8")
                print(f"Formatted: {f}")
    return 1 if (check and dirty > 0) else 0


def _cmd_watch(config: EngineConfig, args: argparse.Namespace) -> int:
    from strata.daemon.watcher import FileChangeSet, WorkspaceWatcher

    engine = BuildEngine(config)
    watcher = WorkspaceWatcher(config.workspace_root)
    print(f"Watching {config.workspace_root} (Ctrl+C to stop)...")
    engine.build(args.targets)

    def on_change(changes: FileChangeSet) -> None:
        print(f"Detected {len(changes.all_changed)} change(s); rebuilding...")
        summary = engine.build(args.targets)
        st = summary.stats
        print(f"Rebuild: {st.executed_targets} executed, {st.cached_targets} cached ({st.wall_time_ms:.1f}ms)")

    try:
        watcher.watch_loop(on_change, poll_interval_s=args.interval)
    except KeyboardInterrupt:
        print("Watch stopped.")
    return 0


def _cmd_pack(config: EngineConfig, args: argparse.Namespace) -> int:
    from strata.toolchains.adapters import collect_target_outputs
    from strata.toolchains.reproducible import create_reproducible_tar, create_reproducible_zip

    engine = BuildEngine(config)
    summary = engine.build(args.targets)
    if not summary.success:
        return 1
    entries = collect_target_outputs(summary.results, config.output_dir)
    if args.format == "zip":
        dig = create_reproducible_zip(entries, args.output)
    else:
        dig = create_reproducible_tar(entries, args.output, gzip_compress=True)
    print(f"Packed {len(entries)} artifact(s) into {args.output} (sha256:{dig.short})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

