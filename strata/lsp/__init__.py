"""Local stdio JSON-RPC 2.0 Language Server Protocol (LSP) for BUILD.strata files."""

from strata.lsp.analyzer import DocumentSnapshot, DocumentSymbol, LspDiagnostic, analyze_document
from strata.lsp.server import StrataLanguageServer

__all__ = [
    "DocumentSnapshot",
    "DocumentSymbol",
    "LspDiagnostic",
    "StrataLanguageServer",
    "analyze_document",
]

