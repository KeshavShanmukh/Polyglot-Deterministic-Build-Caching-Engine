"""Structured error hierarchy and source-span diagnostic rendering."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """Represents a half-open source range within a build file."""

    file: str
    line: int
    column: int
    end_line: int
    end_column: int

    def format_location(self) -> str:
        """Return a concise file:line:column location string."""
        return f"{self.file}:{self.line}:{self.column}"

    def merge(self, other: SourceSpan) -> SourceSpan:
        """Combine two spans from the same file into a covering span."""
        if self.file != other.file:
            return self
        start_before = (self.line, self.column) <= (other.line, other.column)
        end_after = (self.end_line, self.end_column) >= (other.end_line, other.end_column)
        s_line, s_col = (self.line, self.column) if start_before else (other.line, other.column)
        e_line, e_col = (self.end_line, self.end_column) if end_after else (other.end_line, other.end_column)
        return SourceSpan(self.file, s_line, s_col, e_line, e_col)


class StrataError(Exception):
    """Base exception for all Strata engine failures."""

    code: str = "E0000"

    def __init__(
        self,
        message: str,
        *,
        span: Optional[SourceSpan] = None,
        hint: Optional[str] = None,
        source_text: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.span = span
        self.hint = hint
        self.source_text = source_text

    def format_diagnostic(self) -> str:
        """Render a rich diagnostic message with optional source context."""
        lines: list[str] = [f"error[{self.code}]: {self.message}"]
        if self.span is None:
            if self.hint:
                lines.append(f"  hint: {self.hint}")
            return "\n".join(lines)

        lines.append(f"  --> {self.span.format_location()}")
        source = self.source_text
        if source is None:
            path = Path(self.span.file)
            if path.is_file():
                try:
                    source = path.read_text(encoding="utf-8")
                except OSError:
                    source = None

        if source is not None:
            src_lines = source.splitlines()
            if 1 <= self.span.line <= len(src_lines):
                line_num = str(self.span.line)
                gutter = " " * len(line_num)
                src_line = src_lines[self.span.line - 1]
                col_offset = max(0, self.span.column - 1)
                if self.span.end_line == self.span.line:
                    caret_len = max(1, self.span.end_column - self.span.column)
                else:
                    caret_len = max(1, len(src_line) - col_offset)
                lines.append(f"  {gutter} |")
                lines.append(f"  {line_num} | {src_line}")
                lines.append(f"  {gutter} | {' ' * col_offset}{'^' * caret_len}")

        if self.hint:
            lines.append(f"  hint: {self.hint}")
        return "\n".join(lines)

    def __str__(self) -> str:
        return self.format_diagnostic()


class LexError(StrataError):
    """Raised when the DSL lexer encounters invalid characters or literals."""

    code = "E1001"


class ParseError(StrataError):
    """Raised when the DSL parser encounters unexpected syntax."""

    code = "E1002"


class EvalError(StrataError):
    """Raised during deterministic build-file evaluation."""

    code = "E1003"


class ValidationError(StrataError):
    """Raised when static target graph validation fails."""

    code = "E1004"


class GraphCycleError(StrataError):
    """Raised when a cyclic dependency is detected in the build DAG."""

    code = "E2001"

    def __init__(self, cycle: Sequence[str], *, hint: Optional[str] = None) -> None:
        self.cycle = list(cycle)
        chain = " -> ".join(self.cycle)
        super().__init__(
            f"Cyclic dependency detected: {chain}",
            hint=hint or "Break the cycle by extracting shared interfaces or reordering targets.",
        )


class ScheduleError(StrataError):
    """Raised when DAG scheduling cannot make forward progress."""

    code = "E2002"


class CasCorruptionError(StrataError):
    """Raised when a stored CAS object fails SHA-256 integrity verification."""

    code = "E3001"


class SandboxViolationError(StrataError):
    """Raised when an action violates hermetic sandbox guarantees."""

    code = "E4001"


class ExecutionError(StrataError):
    """Raised when a sandboxed build action fails or times out."""

    code = "E4002"

    def __init__(
        self,
        message: str,
        *,
        target: str = "",
        exit_code: int = 1,
        stdout: str = "",
        stderr: str = "",
        timed_out: bool = False,
        hint: Optional[str] = None,
    ) -> None:
        super().__init__(message, hint=hint)
        self.target = target
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.timed_out = timed_out

