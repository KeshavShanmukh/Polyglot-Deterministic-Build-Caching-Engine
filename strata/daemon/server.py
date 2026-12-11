"""Localhost-only persistent build daemon keeping graph and StatCache warm in memory."""

from __future__ import annotations

import json
import os
import secrets
import socketserver
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from strata.core.config import EngineConfig
from strata.core.errors import StrataError
from strata.dag.graph import BuildGraph
from strata.engine import BuildEngine


@dataclass(frozen=True, slots=True)
class DaemonStatus:
    """Runtime status snapshot reported by a live BuildDaemonServer."""

    host: str
    port: int
    pid: int
    builds_served: int
    graph_targets: int
    uptime_s: float


class _DaemonTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class BuildDaemonServer:
    """Warm local IPC build server bound strictly to loopback 127.0.0.1."""

    def __init__(self, config: EngineConfig, *, host: str = "127.0.0.1", port: int = 0) -> None:
        self.config = config
        self.host = host
        self.requested_port = port
        self.token = secrets.token_hex(24)
        self._engine = BuildEngine(config)
        self._cached_graph: Optional[BuildGraph] = None
        self._lock = threading.Lock()
        self._builds_served = 0
        self._start_ns = time.monotonic_ns()
        self._tcp: Optional[_DaemonTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.state_file = config.cache_dir.parent / "daemon.json"

    @property
    def port(self) -> int:
        if self._tcp is None:
            raise RuntimeError("Daemon server has not been started")
        return int(self._tcp.server_address[1])

    def start(self) -> None:
        """Bind loopback socket, write connection descriptor, and start serving thread."""
        daemon = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                while True:
                    line = self.rfile.readline()
                    if not line:
                        break
                    try:
                        req = json.loads(line.decode("utf-8"))
                    except json.JSONDecodeError as exc:
                        resp = {"ok": False, "error": f"Invalid JSON: {exc}"}
                        self.wfile.write((json.dumps(resp) + "\n").encode("utf-8"))
                        self.wfile.flush()
                        continue
                    resp = daemon._dispatch(req)
                    self.wfile.write((json.dumps(resp) + "\n").encode("utf-8"))
                    self.wfile.flush()
                    if req.get("op") == "shutdown" and resp.get("ok"):
                        break

        self._tcp = _DaemonTCPServer((self.host, self.requested_port), Handler)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(
            json.dumps(
                {
                    "host": self.host,
                    "port": int(self._tcp.server_address[1]) if self._tcp is not None else 0,
                    "pid": os.getpid(),
                    "token": self.token,
                }
            ),
            encoding="utf-8",
        )
        self._thread = threading.Thread(target=self._tcp.serve_forever, name="strata-daemon", daemon=True)
        self._thread.start()

    def serve_streams(self, reader: Any, writer: Any) -> None:
        """Serve JSON-lines daemon RPCs over pipe/stdio streams without TCP sockets."""
        while True:
            line = reader.readline()
            if not line:
                break
            raw = line.decode("utf-8") if isinstance(line, (bytes, bytearray)) else line
            try:
                req = json.loads(raw)
            except json.JSONDecodeError as exc:
                resp = {"ok": False, "error": f"Invalid JSON: {exc}"}
            else:
                resp = self._dispatch(req)
            encoded = json.dumps(resp) + "\n"
            writer.write(encoded.encode("utf-8") if isinstance(line, (bytes, bytearray)) else encoded)
            writer.flush()
            if isinstance(resp, dict) and resp.get("shutting_down"):
                break

    def dispatch_local(self, op: str, **kwargs: Any) -> dict[str, Any]:
        """Invoke a daemon RPC directly in-process with the session token."""
        return self._dispatch({"op": op, "token": self.token, **kwargs})

    def stop(self) -> None:
        """Shutdown daemon socket and remove connection descriptor."""
        if self._tcp is not None:
            self._tcp.shutdown()
            self._tcp.server_close()
            self._tcp = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.state_file.unlink(missing_ok=True)

    def _dispatch(self, req: dict[str, Any]) -> dict[str, Any]:
        if req.get("token") != self.token:
            return {"ok": False, "error": "Unauthorized daemon token"}

        op = str(req.get("op", ""))
        if op == "ping":
            return {"ok": True, "pong": True, "pid": os.getpid()}

        if op == "status":
            with self._lock:
                count = len(self._cached_graph) if self._cached_graph else 0
                builds = self._builds_served
            uptime = (time.monotonic_ns() - self._start_ns) / 1_000_000_000.0
            return {
                "ok": True,
                "status": {
                    "host": self.host,
                    "port": int(self._tcp.server_address[1]) if self._tcp is not None else 0,
                    "pid": os.getpid(),
                    "builds_served": builds,
                    "graph_targets": count,
                    "uptime_s": round(uptime, 3),
                },
            }

        if op == "invalidate":
            with self._lock:
                self._cached_graph = None
            return {"ok": True}

        if op == "build":
            targets = req.get("targets", [])
            try:
                with self._lock:
                    summary = self._engine.build(targets)
                    self._cached_graph = self._engine.load_graph(verify_sources_exist=False)
                    self._builds_served += 1
                st = summary.stats
                return {
                    "ok": summary.success,
                    "stats": {
                        "total_targets": st.total_targets,
                        "executed_targets": st.executed_targets,
                        "cached_targets": st.cached_targets,
                        "failed_targets": st.failed_targets,
                        "wall_time_ms": st.wall_time_ms,
                    },
                    "errors": list(summary.errors),
                }
            except StrataError as exc:
                return {"ok": False, "error": exc.format_diagnostic()}

        if op == "shutdown":
            threading.Thread(target=self.stop, daemon=True).start()
            return {"ok": True, "shutting_down": True}

        return {"ok": False, "error": f"Unknown daemon operation: {op!r}"}


class BuildDaemonClient:
    """Connects to a running local BuildDaemonServer over loopback TCP."""

    def __init__(self, host: str, port: int, token: str, *, timeout_s: float = 30.0) -> None:
        self.host = host
        self.port = port
        self.token = token
        self.timeout_s = timeout_s

    @classmethod
    def from_state_file(cls, state_file: Path) -> BuildDaemonClient:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        return cls(host=str(raw["host"]), port=int(raw["port"]), token=str(raw["token"]))

    def request(self, op: str, **kwargs: Any) -> dict[str, Any]:
        import socket

        payload = {"op": op, "token": self.token, **kwargs}
        with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as sock:
            with sock.makefile("rwb") as stream:
                stream.write((json.dumps(payload) + "\n").encode("utf-8"))
                stream.flush()
                line = stream.readline()
                if not line:
                    raise ConnectionError("Daemon closed connection unexpectedly")
                resp = json.loads(line.decode("utf-8"))
                if not isinstance(resp, dict):
                    raise ValueError("Invalid daemon response")
                return resp

    def build(self, targets: list[str] | None = None) -> dict[str, Any]:
        return self.request("build", targets=targets or [])

    def status(self) -> DaemonStatus:
        resp = self.request("status")
        if not resp.get("ok"):
            raise RuntimeError(resp.get("error", "Failed to query daemon status"))
        st = resp["status"]
        return DaemonStatus(
            host=str(st["host"]),
            port=int(st["port"]),
            pid=int(st["pid"]),
            builds_served=int(st["builds_served"]),
            graph_targets=int(st["graph_targets"]),
            uptime_s=float(st["uptime_s"]),
        )

