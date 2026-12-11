"""Thread-safe local telemetry, build event bus, and Chrome-Trace exporter."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Optional


@dataclass(frozen=True, slots=True)
class TraceEvent:
    """Single timeline event compatible with Chrome Trace Event Format."""

    name: str
    cat: str
    ph: str
    ts_us: int
    dur_us: int
    pid: int
    tid: int
    args: dict[str, object]


@dataclass(frozen=True, slots=True)
class BuildEvent:
    """High-level build progress notification."""

    kind: str
    target_id: str
    message: str
    timestamp_s: float
    worker_id: int = 0
    duration_ms: float = 0.0
    cache_hit: str = "miss"


class TelemetryCollector:
    """Collects execution events and exports local JSON trace timelines."""

    def __init__(self, listener: Optional[Callable[[BuildEvent], None]] = None) -> None:
        self._lock = threading.Lock()
        self._start_ns = time.perf_counter_ns()
        self._events: list[BuildEvent] = []
        self._traces: list[TraceEvent] = []
        self._listener = listener

    def elapsed_us(self) -> int:
        return (time.perf_counter_ns() - self._start_ns) // 1000

    def emit(
        self,
        kind: str,
        target_id: str,
        message: str,
        *,
        worker_id: int = 0,
        duration_ms: float = 0.0,
        cache_hit: str = "miss",
    ) -> None:
        event = BuildEvent(
            kind=kind,
            target_id=target_id,
            message=message,
            timestamp_s=self.elapsed_us() / 1_000_000.0,
            worker_id=worker_id,
            duration_ms=duration_ms,
            cache_hit=cache_hit,
        )
        with self._lock:
            self._events.append(event)
        if self._listener is not None:
            self._listener(event)

    def record_span(
        self,
        name: str,
        category: str,
        start_us: int,
        end_us: int,
        *,
        worker_id: int = 0,
        args: Optional[dict[str, object]] = None,
    ) -> None:
        dur = max(1, end_us - start_us)
        trace = TraceEvent(
            name=name,
            cat=category,
            ph="X",
            ts_us=start_us,
            dur_us=dur,
            pid=1,
            tid=worker_id,
            args=args or {},
        )
        with self._lock:
            self._traces.append(trace)

    def events(self) -> list[BuildEvent]:
        with self._lock:
            return list(self._events)

    def trace_events(self) -> list[TraceEvent]:
        with self._lock:
            return list(self._traces)

    def export_chrome_trace(self, output_path: Path) -> Path:
        """Write collected spans as a self-contained Chrome Trace JSON file."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            payload = {
                "traceEvents": [
                    {
                        "name": t.name,
                        "cat": t.cat,
                        "ph": t.ph,
                        "ts": t.ts_us,
                        "dur": t.dur_us,
                        "pid": t.pid,
                        "tid": t.tid,
                        "args": t.args,
                    }
                    for t in self._traces
                ],
                "displayTimeUnit": "ms",
            }
        output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return output_path

