"""Content-Length framed JSON-RPC 2.0 transport over stdio or in-memory streams."""

from __future__ import annotations

import json
from typing import Any, BinaryIO, Optional


class JsonRpcTransport:
    """Reads and writes LSP messages using standard HTTP-style Content-Length headers."""

    def __init__(self, reader: BinaryIO, writer: BinaryIO) -> None:
        self._reader = reader
        self._writer = writer

    def read_message(self) -> Optional[dict[str, Any]]:
        """Read one framed JSON-RPC message; return None on clean EOF."""
        headers: dict[str, str] = {}
        while True:
            raw_line = self._reader.readline()
            if not raw_line:
                return None
            line = raw_line.decode("ascii", errors="replace").strip()
            if line == "":
                break
            if ":" in line:
                key, val = line.split(":", 1)
                headers[key.strip().lower()] = val.strip()

        if "content-length" not in headers:
            raise ValueError("Missing Content-Length header in LSP stream")
        length = int(headers["content-length"])
        body = self._reader.read(length)
        if len(body) < length:
            return None
        parsed = json.loads(body.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("LSP payload must be a JSON object")
        return parsed

    def write_message(self, payload: dict[str, Any]) -> None:
        """Serialize and flush one Content-Length framed JSON-RPC message."""
        encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        header = f"Content-Length: {len(encoded)}\r\nContent-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n".encode(
            "ascii"
        )
        self._writer.write(header)
        self._writer.write(encoded)
        self._writer.flush()

