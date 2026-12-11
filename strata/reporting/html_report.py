"""Generates zero-dependency offline HTML5/SVG build flamegraph & DAG reports."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Sequence

from strata.core.telemetry import TraceEvent
from strata.core.types import BuildSummary, CacheHitKind
from strata.dag.graph import BuildGraph


def generate_html_report(
    *,
    summary: BuildSummary,
    graph: BuildGraph,
    trace_events: Sequence[TraceEvent],
    output_path: Path,
    title: str = "Strata Deterministic Build Report",
) -> Path:
    """Render a standalone HTML5/SVG report showing worker timelines and critical path."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    st = summary.stats
    cp = set(graph.critical_path())
    timeline_svg = _render_timeline_svg(trace_events)

    rows_html: list[str] = []
    for tid in graph.topological_order():
        res = summary.results.get(tid)
        spec = graph.get(tid)
        is_cp = tid in cp
        badge = '<span class="badge cp">CRITICAL</span>' if is_cp else ""
        if res is None:
            status_cls = "skipped"
            status_txt = "SKIPPED"
            dur_txt = "-"
            digest_txt = "-"
        else:
            status_cls = "hit" if res.cache_hit != CacheHitKind.MISS else "miss"
            status_txt = "CACHE HIT" if res.cache_hit != CacheHitKind.MISS else "EXECUTED"
            dur_txt = f"{res.duration_ms:.2f} ms"
            digest_txt = ", ".join(f"{a.rel_path}:{a.digest.short}" for a in res.outputs) or "(phony)"

        rows_html.append(
            "<tr>"
            f"<td><code>{html.escape(tid)}</code> {badge}</td>"
            f"<td>{html.escape(spec.rule_name)}</td>"
            f'<td><span class="pill {status_cls}">{status_txt}</span></td>'
            f"<td class=\"num\">{dur_txt}</td>"
            f"<td><code>{html.escape(digest_txt)}</code></td>"
            "</tr>"
        )

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  :root {{
    --bg: #0f172a; --panel: #1e293b; --border: #334155;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8;
    --hit: #22c55e; --miss: #f59e0b; --cp: #f43f5e;
  }}
  body {{ margin: 0; padding: 24px; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); }}
  h1, h2 {{ margin: 0 0 12px 0; font-weight: 600; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 16px 0 24px; }}
  .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 14px; }}
  .card .label {{ color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; }}
  .card .value {{ font-size: 22px; font-weight: 700; margin-top: 4px; color: var(--accent); }}
  .panel {{ background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 16px; margin-bottom: 20px; overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); font-weight: 600; }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }}
  .pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }}
  .pill.hit {{ background: rgba(34, 197, 94, 0.18); color: var(--hit); }}
  .pill.miss {{ background: rgba(245, 158, 11, 0.18); color: var(--miss); }}
  .pill.skipped {{ background: rgba(148, 163, 184, 0.2); color: var(--muted); }}
  .badge.cp {{ background: rgba(244, 63, 94, 0.2); color: var(--cp); font-size: 10px; padding: 1px 6px; border-radius: 4px; margin-left: 6px; }}
</style>
</head>
<body>
  <h1>{html.escape(title)}</h1>
  <div class="grid">
    <div class="card"><div class="label">Status</div><div class="value">{"PASS" if summary.success else "FAIL"}</div></div>
    <div class="card"><div class="label">Total Targets</div><div class="value">{st.total_targets}</div></div>
    <div class="card"><div class="label">Cache Hit Ratio</div><div class="value">{st.cache_hit_ratio * 100:.1f}%</div></div>
    <div class="card"><div class="label">Wall Time</div><div class="value">{st.wall_time_ms:.1f} ms</div></div>
    <div class="card"><div class="label">Critical Path</div><div class="value">{st.critical_path_ms:.1f} ms</div></div>
    <div class="card"><div class="label">CAS Written</div><div class="value">{st.bytes_written_to_cas} B</div></div>
  </div>
  <div class="panel">
    <h2>Worker Execution Timeline</h2>
    {timeline_svg}
  </div>
  <div class="panel">
    <h2>Target Breakdown (Topological Order)</h2>
    <table>
      <thead><tr><th>Target</th><th>Rule</th><th>Outcome</th><th style="text-align:right">Duration</th><th>Artifacts</th></tr></thead>
      <tbody>{"".join(rows_html)}</tbody>
    </table>
  </div>
</body>
</html>
"""
    output_path.write_text(doc, encoding="utf-8")
    return output_path


def _render_timeline_svg(events: Sequence[TraceEvent]) -> str:
    if not events:
        return '<p style="color:#94a3b8">No worker timeline spans recorded.</p>'

    workers = sorted({e.tid for e in events})
    worker_row = {w: idx for idx, w in enumerate(workers)}
    min_ts = min(e.ts_us for e in events)
    max_ts = max(e.ts_us + e.dur_us for e in events)
    span_us = max(1, max_ts - min_ts)

    left_pad = 80
    width = 860
    plot_w = width - left_pad - 20
    row_h = 28
    height = 36 + len(workers) * row_h

    bars: list[str] = []
    for idx, w in enumerate(workers):
        y = 20 + idx * row_h
        bars.append(
            f'<text x="10" y="{y + 16}" fill="#94a3b8" font-size="11" font-family="monospace">worker-{w}</text>'
        )
        bars.append(
            f'<line x1="{left_pad}" y1="{y + 22}" x2="{width - 20}" y2="{y + 22}" stroke="#334155" stroke-width="1"/>'
        )

    for ev in events:
        row = worker_row[ev.tid]
        y = 20 + row * row_h
        x = left_pad + ((ev.ts_us - min_ts) / span_us) * plot_w
        w = max(3.0, (ev.dur_us / span_us) * plot_w)
        is_hit = "action_cache" in ev.cat
        fill = "#22c55e" if is_hit else "#f59e0b"
        label = html.escape(f"{ev.name} ({ev.dur_us / 1000.0:.2f}ms)")
        bars.append(
            f'<g><rect x="{x:.1f}" y="{y + 2}" width="{w:.1f}" height="18" rx="3" fill="{fill}" opacity="0.88">'
            f"<title>{label}</title></rect></g>"
        )

    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" xmlns="http://www.w3.org/2000/svg">'
        + "".join(bars)
        + "</svg>"
    )

