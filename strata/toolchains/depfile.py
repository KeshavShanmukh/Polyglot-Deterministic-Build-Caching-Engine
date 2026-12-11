"""Parser for GCC/Clang/Make `.d` header dependency discovery files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class DepfileRule:
    """Single target -> prerequisites mapping parsed from a `.d` depfile."""

    targets: tuple[str, ...]
    prerequisites: tuple[str, ...]


def parse_depfile(content: str) -> list[DepfileRule]:
    """Parse Makefile-syntax `.d` depfiles handling continuations and escaped spaces."""
    unfolded = _unfold_continuations(content)
    rules: list[DepfileRule] = []
    for raw_line in unfolded.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        split_idx = _find_target_separator(line)
        if split_idx < 0:
            continue
        lhs = line[:split_idx]
        rhs = line[split_idx + 1 :]
        targets = tuple(_split_escaped_tokens(lhs))
        prereqs = tuple(_split_escaped_tokens(rhs))
        if targets:
            rules.append(DepfileRule(targets=targets, prerequisites=prereqs))
    return rules


def parse_depfile_path(path: Path) -> list[DepfileRule]:
    return parse_depfile(path.read_text(encoding="utf-8", errors="replace"))


def _unfold_continuations(text: str) -> str:
    text = text.replace("\r\n", "\n")
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] == "\n":
            out.append(" ")
            i += 2
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _find_target_separator(line: str) -> int:
    """Locate the rule colon, ignoring Windows drive colons (e.g. C:\\...) and escaped colons."""
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\":
            i += 2
            continue
        if ch == ":":
            # Windows drive letter like C:\ or C:/
            if i == 1 and line[0].isalpha() and i + 1 < n and line[i + 1] in ("\\", "/"):
                i += 1
                continue
            if i >= 2 and line[i - 1].isalpha() and line[i - 2] in (" ", "\t") and i + 1 < n and line[i + 1] in ("\\", "/"):
                i += 1
                continue
            return i
        i += 1
    return -1


def _split_escaped_tokens(segment: str) -> list[str]:
    tokens: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(segment)
    while i < n:
        ch = segment[i]
        if ch == "\\":
            if i + 1 < n and segment[i + 1] in (" ", "\t", "#", ":", "$", "\\"):
                buf.append(segment[i + 1])
                i += 2
                continue
            buf.append(ch)
            i += 1
            continue
        if ch in (" ", "\t"):
            if buf:
                tokens.append("".join(buf))
                buf.clear()
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        tokens.append("".join(buf))
    return tokens

