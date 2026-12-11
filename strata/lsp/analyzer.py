"""Static AST analyzer, symbol index, diagnostics, hover, definition, and completions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlparse
from urllib.request import pathname2url

from strata.core.errors import SourceSpan, StrataError
from strata.dsl.ast_nodes import FnDecl, ImportStmt, LetStmt, ModuleNode, RuleDecl, TargetDecl
from strata.dsl.evaluator import Evaluator
from strata.dsl.parser import parse_source
from strata.dsl.tokens import KEYWORDS

BUILTIN_DOCS: dict[str, str] = {
    "glob": "`glob(*patterns, exclude=[]) -> list[str]`\nDeterministically match sorted files inside the current package directory.",
    "len": "`len(obj) -> int`\nReturn the length of a list, dict, or string.",
    "sorted": "`sorted(items, reverse=false) -> list`\nReturn a new sorted list.",
    "unique": "`unique(items) -> list`\nDeduplicate items while preserving first-seen order.",
    "flatten": "`flatten(nested) -> list`\nFlatten one level of nested lists.",
    "map": "`map(fn, items) -> list`\nApply a function or lambda to every item.",
    "filter": "`filter(fn, items) -> list`\nKeep items where predicate returns truthy.",
    "path_join": "`path_join(*parts) -> str`\nJoin normalized POSIX path segments.",
    "basename": "`basename(path) -> str`\nReturn final path component.",
    "dirname": "`dirname(path) -> str`\nReturn parent directory path.",
    "ext": "`ext(path) -> str`\nReturn file extension including leading dot.",
    "replace_ext": "`replace_ext(path, new_ext) -> str`\nReplace file extension cleanly.",
    "format": "`format(template, *args, **kwargs) -> str`\nFormat string placeholders deterministically.",
    "sha256_str": "`sha256_str(text) -> str`\nCompute deterministic SHA-256 hex digest of UTF-8 text.",
    "platform_os": "`platform_os() -> str`\nReturn normalized OS ('windows', 'linux', 'macos').",
    "platform_arch": "`platform_arch() -> str`\nReturn normalized CPU architecture ('x86_64', 'aarch64', ...).",
    "select": "`select(mapping, default=null) -> any`\nPick platform-specific configuration value.",
    "assert_eq": "`assert_eq(actual, expected, message=...) -> bool`\nFail evaluation if actual != expected.",
    "fail": "`fail(message=...) -> null`\nAbort build-file evaluation with diagnostic error.",
}


@dataclass(frozen=True, slots=True)
class LspDiagnostic:
    line: int
    column: int
    end_line: int
    end_column: int
    severity: int  # 1=Error, 2=Warning, 3=Info
    code: str
    message: str

    def to_lsp(self) -> dict[str, object]:
        return {
            "range": {
                "start": {"line": max(0, self.line - 1), "character": max(0, self.column - 1)},
                "end": {"line": max(0, self.end_line - 1), "character": max(0, self.end_column - 1)},
            },
            "severity": self.severity,
            "code": self.code,
            "source": "strata-dsl",
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class DocumentSymbol:
    name: str
    kind: int  # LSP SymbolKind (12=Function, 5=Class/Rule, 13=Variable, 2=Module/Target)
    detail: str
    span: SourceSpan

    def to_lsp(self) -> dict[str, object]:
        rng = {
            "start": {"line": max(0, self.span.line - 1), "character": max(0, self.span.column - 1)},
            "end": {"line": max(0, self.span.end_line - 1), "character": max(0, self.span.end_column - 1)},
        }
        return {
            "name": self.name,
            "kind": self.kind,
            "detail": self.detail,
            "range": rng,
            "selectionRange": rng,
        }


@dataclass(frozen=True, slots=True)
class DocumentSnapshot:
    uri: str
    path: Path
    text: str
    module: Optional[ModuleNode]
    diagnostics: tuple[LspDiagnostic, ...]
    symbols: tuple[DocumentSymbol, ...]
    imports: tuple[ImportStmt, ...]


def uri_to_path(uri: str) -> Path:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return Path(uri)
    raw = unquote(parsed.path)
    # Windows file:///C:/... leaves leading slash before drive letter
    if len(raw) >= 3 and raw[0] == "/" and raw[2] == ":":
        raw = raw[1:]
    return Path(raw)


def path_to_uri(path: Path) -> str:
    return "file:" + pathname2url(str(path.resolve()))


def analyze_document(uri: str, text: str, workspace_root: Path) -> DocumentSnapshot:
    """Parse and evaluate a BUILD.strata document, collecting symbols and diagnostics."""
    file_path = uri_to_path(uri)
    diagnostics: list[LspDiagnostic] = []
    symbols: list[DocumentSymbol] = []
    imports: list[ImportStmt] = []
    module: Optional[ModuleNode] = None

    try:
        module = parse_source(text, str(file_path))
        for stmt in module.statements:
            if isinstance(stmt, FnDecl):
                params = ", ".join(p.name for p in stmt.params)
                symbols.append(DocumentSymbol(stmt.name, 12, f"fn({params})", stmt.span))
            elif isinstance(stmt, RuleDecl):
                symbols.append(DocumentSymbol(stmt.name, 5, "rule", stmt.span))
            elif isinstance(stmt, TargetDecl):
                symbols.append(DocumentSymbol(stmt.name, 2, "target", stmt.span))
            elif isinstance(stmt, LetStmt):
                symbols.append(DocumentSymbol(stmt.name, 13, "let", stmt.span))
            elif isinstance(stmt, ImportStmt):
                imports.append(stmt)

        pkg_dir = file_path.parent if file_path.parent.exists() else workspace_root
        evaluator = Evaluator(workspace_root)
        evaluator.evaluate_module(
            module,
            package_dir=pkg_dir,
            package_name="",
            source_file=str(file_path),
        )
    except StrataError as exc:
        span = exc.span or SourceSpan(str(file_path), 1, 1, 1, 1)
        diagnostics.append(
            LspDiagnostic(
                line=span.line,
                column=span.column,
                end_line=span.end_line,
                end_column=max(span.end_column, span.column + 1),
                severity=1,
                code=exc.code,
                message=exc.message,
            )
        )

    return DocumentSnapshot(
        uri=uri,
        path=file_path,
        text=text,
        module=module,
        diagnostics=tuple(diagnostics),
        symbols=tuple(symbols),
        imports=tuple(imports),
    )


def word_at_position(text: str, line_zero: int, char_zero: int) -> str:
    """Extract identifier token under a 0-based LSP cursor position."""
    lines = text.splitlines()
    if line_zero < 0 or line_zero >= len(lines):
        return ""
    line = lines[line_zero]
    if char_zero < 0 or char_zero > len(line):
        return ""
    idx = min(char_zero, max(0, len(line) - 1)) if line else 0
    if not line or not (line[idx].isalnum() or line[idx] == "_"):
        if char_zero > 0 and (line[char_zero - 1].isalnum() or line[char_zero - 1] == "_"):
            idx = char_zero - 1
        else:
            return ""
    start = idx
    while start > 0 and (line[start - 1].isalnum() or line[start - 1] == "_"):
        start -= 1
    end = idx
    while end < len(line) and (line[end].isalnum() or line[end] == "_"):
        end += 1
    return line[start:end]


def build_completions(snapshot: Optional[DocumentSnapshot]) -> list[dict[str, object]]:
    """Build LSP CompletionItems for keywords, builtins, and local symbols."""
    items: list[dict[str, object]] = []
    for kw in sorted(KEYWORDS):
        items.append({"label": kw, "kind": 14, "detail": "keyword"})
    for name, doc in sorted(BUILTIN_DOCS.items()):
        items.append({"label": name, "kind": 3, "detail": "builtin", "documentation": doc})
    if snapshot is not None:
        for sym in snapshot.symbols:
            items.append({"label": sym.name, "kind": 6, "detail": sym.detail})
    return items

