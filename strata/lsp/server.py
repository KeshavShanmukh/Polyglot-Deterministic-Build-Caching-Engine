"""JSON-RPC 2.0 Language Server dispatcher for BUILD.strata IDE support."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, BinaryIO, Optional

from strata import __version__
from strata.core.errors import StrataError
from strata.dsl.formatter import format_module
from strata.dsl.parser import parse_source
from strata.lsp.analyzer import (
    BUILTIN_DOCS,
    DocumentSnapshot,
    analyze_document,
    build_completions,
    path_to_uri,
    uri_to_path,
    word_at_position,
)
from strata.lsp.transport import JsonRpcTransport


class StrataLanguageServer:
    """Handles LSP lifecycle, diagnostics, hover, definition, completion, and formatting."""

    def __init__(
        self,
        workspace_root: Path,
        reader: Optional[BinaryIO] = None,
        writer: Optional[BinaryIO] = None,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        in_stream = reader if reader is not None else sys.stdin.buffer
        out_stream = writer if writer is not None else sys.stdout.buffer
        self.transport = JsonRpcTransport(in_stream, out_stream)
        self.documents: dict[str, DocumentSnapshot] = {}
        self._shutdown_requested = False
        self._running = True

    def serve_forever(self) -> int:
        """Run the blocking stdio JSON-RPC message loop until exit."""
        while self._running:
            msg = self.transport.read_message()
            if msg is None:
                break
            self.handle_message(msg)
        return 0 if self._shutdown_requested else 1

    def handle_message(self, msg: dict[str, Any]) -> None:
        """Dispatch a single JSON-RPC request or notification."""
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "exit":
            self._running = False
            return

        if req_id is not None:
            try:
                result = self._handle_request(str(method), params)
                self.transport.write_message({"jsonrpc": "2.0", "id": req_id, "result": result})
            except Exception as exc:
                self.transport.write_message(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32603, "message": str(exc)},
                    }
                )
        else:
            self._handle_notification(str(method), params)

    def _handle_request(self, method: str, params: dict[str, Any]) -> Any:
        if method == "initialize":
            root_uri = params.get("rootUri")
            if isinstance(root_uri, str) and root_uri:
                self.workspace_root = uri_to_path(root_uri).resolve()
            return {
                "serverInfo": {"name": "strata-lsp", "version": __version__},
                "capabilities": {
                    "textDocumentSync": 1,  # Full document sync
                    "hoverProvider": True,
                    "definitionProvider": True,
                    "documentSymbolProvider": True,
                    "documentFormattingProvider": True,
                    "completionProvider": {"triggerCharacters": [".", ":"]},
                },
            }

        if method == "shutdown":
            self._shutdown_requested = True
            return None

        if method == "textDocument/hover":
            return self._on_hover(params)
        if method == "textDocument/definition":
            return self._on_definition(params)
        if method == "textDocument/completion":
            uri = str(params.get("textDocument", {}).get("uri", ""))
            return {"isIncomplete": False, "items": build_completions(self.documents.get(uri))}
        if method == "textDocument/documentSymbol":
            uri = str(params.get("textDocument", {}).get("uri", ""))
            snap = self.documents.get(uri)
            return [s.to_lsp() for s in snap.symbols] if snap else []
        if method == "textDocument/formatting":
            return self._on_formatting(params)

        return None

    def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
        if method == "textDocument/didOpen":
            doc = params.get("textDocument", {})
            self._update_document(str(doc.get("uri", "")), str(doc.get("text", "")))
        elif method == "textDocument/didChange":
            uri = str(params.get("textDocument", {}).get("uri", ""))
            changes = params.get("contentChanges", [])
            if changes:
                self._update_document(uri, str(changes[-1].get("text", "")))
        elif method == "textDocument/didClose":
            uri = str(params.get("textDocument", {}).get("uri", ""))
            self.documents.pop(uri, None)
            self._publish_diagnostics(uri, [])
        elif method == "textDocument/didSave":
            uri = str(params.get("textDocument", {}).get("uri", ""))
            text = params.get("text")
            if isinstance(text, str):
                self._update_document(uri, text)

    def _update_document(self, uri: str, text: str) -> None:
        snap = analyze_document(uri, text, self.workspace_root)
        self.documents[uri] = snap
        self._publish_diagnostics(uri, [d.to_lsp() for d in snap.diagnostics])

    def _publish_diagnostics(self, uri: str, diagnostics: list[dict[str, object]]) -> None:
        self.transport.write_message(
            {
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": uri, "diagnostics": diagnostics},
            }
        )

    def _on_hover(self, params: dict[str, Any]) -> Optional[dict[str, object]]:
        uri = str(params.get("textDocument", {}).get("uri", ""))
        pos = params.get("position", {})
        snap = self.documents.get(uri)
        if snap is None:
            return None
        word = word_at_position(snap.text, int(pos.get("line", 0)), int(pos.get("character", 0)))
        if not word:
            return None
        if word in BUILTIN_DOCS:
            return {"contents": {"kind": "markdown", "value": BUILTIN_DOCS[word]}}
        for sym in snap.symbols:
            if sym.name == word:
                return {
                    "contents": {
                        "kind": "markdown",
                        "value": f"**{sym.detail}** `{sym.name}` (line {sym.span.line})",
                    }
                }
        return None

    def _on_definition(self, params: dict[str, Any]) -> Optional[dict[str, object]]:
        uri = str(params.get("textDocument", {}).get("uri", ""))
        pos = params.get("position", {})
        snap = self.documents.get(uri)
        if snap is None:
            return None
        word = word_at_position(snap.text, int(pos.get("line", 0)), int(pos.get("character", 0)))
        if not word:
            return None

        for sym in snap.symbols:
            if sym.name == word:
                return {
                    "uri": uri,
                    "range": {
                        "start": {"line": max(0, sym.span.line - 1), "character": max(0, sym.span.column - 1)},
                        "end": {"line": max(0, sym.span.end_line - 1), "character": max(0, sym.span.end_column - 1)},
                    },
                }

        # Resolve symbols imported from external .strata files
        for imp in snap.imports:
            target_path = (
                (self.workspace_root / imp.path[2:]).resolve()
                if imp.path.startswith("//")
                else (snap.path.parent / imp.path).resolve()
            )
            if target_path.is_file() and (word in imp.symbols or imp.alias == word):
                return {
                    "uri": path_to_uri(target_path),
                    "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 0}},
                }
        return None

    def _on_formatting(self, params: dict[str, Any]) -> list[dict[str, object]]:
        uri = str(params.get("textDocument", {}).get("uri", ""))
        snap = self.documents.get(uri)
        if snap is None:
            return []
        try:
            formatted = format_module(parse_source(snap.text, str(snap.path)))
        except StrataError:
            return []
        lines = snap.text.splitlines()
        end_line = len(lines)
        end_char = len(lines[-1]) if lines else 0
        return [
            {
                "range": {
                    "start": {"line": 0, "character": 0},
                    "end": {"line": end_line, "character": end_char},
                },
                "newText": formatted,
            }
        ]

