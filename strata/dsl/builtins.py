"""Deterministic pure built-in functions for the Strata build-file DSL."""

from __future__ import annotations

import hashlib
import posixpath
from pathlib import Path
from typing import Any, Callable

from strata.core.errors import EvalError, SourceSpan
from strata.core.types import PlatformInfo


class BuiltinFn:
    """Wrapper for a deterministic native function exposed to the DSL."""

    def __init__(self, name: str, fn: Callable[..., Any]) -> None:
        self.name = name
        self.fn = fn

    def __call__(self, args: list[Any], kwargs: dict[str, Any], span: SourceSpan) -> Any:
        try:
            return self.fn(*args, **kwargs)
        except EvalError:
            raise
        except Exception as exc:
            raise EvalError(f"Error in built-in '{self.name}': {exc}", span=span) from exc

    def __repr__(self) -> str:
        return f"<builtin {self.name}>"


def create_builtins(
    package_dir: Path,
    workspace_root: Path,
    invoke_callable: Callable[[Any, list[Any], dict[str, Any], SourceSpan], Any],
) -> dict[str, BuiltinFn]:
    """Build the deterministic built-in function table bound to a package directory."""
    platform_info = PlatformInfo.current()

    def fn_glob(*patterns: str, exclude: list[str] | None = None) -> list[str]:
        if not patterns:
            return []
        excluded: set[str] = set()
        for ex in exclude or []:
            for match in package_dir.glob(ex):
                if match.is_file():
                    excluded.add(match.relative_to(package_dir).as_posix())

        found: set[str] = set()
        resolved_pkg = package_dir.resolve()
        resolved_ws = workspace_root.resolve()
        for pat in patterns:
            if Path(pat).is_absolute() or ".." in Path(pat).parts:
                raise ValueError(f"glob pattern must stay inside package directory: {pat!r}")
            for match in package_dir.glob(pat):
                if match.is_file():
                    resolved_match = match.resolve()
                    if not (resolved_match.is_relative_to(resolved_pkg) and resolved_match.is_relative_to(resolved_ws)):
                        continue
                    rel = match.relative_to(package_dir).as_posix()
                    if rel not in excluded:
                        found.add(rel)
        return sorted(found)

    def fn_len(obj: Any) -> int:
        return len(obj)

    def fn_str(obj: Any) -> str:
        if obj is True:
            return "true"
        if obj is False:
            return "false"
        if obj is None:
            return "null"
        return str(obj)

    def fn_int(obj: Any) -> int:
        return int(obj)

    def fn_range(start: int, stop: int | None = None, step: int = 1) -> list[int]:
        if stop is None:
            return list(range(start))
        return list(range(start, stop, step))

    def fn_sorted(items: list[Any], *, reverse: bool = False) -> list[Any]:
        return sorted(items, reverse=reverse)

    def fn_unique(items: list[Any]) -> list[Any]:
        seen: list[Any] = []
        for item in items:
            if item not in seen:
                seen.append(item)
        return seen

    def fn_flatten(nested: list[Any]) -> list[Any]:
        out: list[Any] = []
        for item in nested:
            if isinstance(item, list):
                out.extend(item)
            else:
                out.append(item)
        return out

    def fn_enumerate(items: list[Any]) -> list[list[Any]]:
        return [[idx, val] for idx, val in enumerate(items)]

    def fn_zip(*iterables: list[Any]) -> list[list[Any]]:
        return [list(group) for group in zip(*iterables)]

    def fn_map(func: Any, items: list[Any]) -> list[Any]:
        dummy_span = SourceSpan("<builtin:map>", 1, 1, 1, 1)
        return [invoke_callable(func, [item], {}, dummy_span) for item in items]

    def fn_filter(func: Any, items: list[Any]) -> list[Any]:
        dummy_span = SourceSpan("<builtin:filter>", 1, 1, 1, 1)
        return [item for item in items if bool(invoke_callable(func, [item], {}, dummy_span))]

    def fn_path_join(*parts: str) -> str:
        cleaned = [p.replace("\\", "/") for p in parts if p]
        return posixpath.normpath(posixpath.join(*cleaned)) if cleaned else ""

    def fn_basename(path: str) -> str:
        return posixpath.basename(path.replace("\\", "/"))

    def fn_dirname(path: str) -> str:
        return posixpath.dirname(path.replace("\\", "/"))

    def fn_ext(path: str) -> str:
        _, suffix = posixpath.splitext(path.replace("\\", "/"))
        return suffix

    def fn_replace_ext(path: str, new_ext: str) -> str:
        stem, _ = posixpath.splitext(path.replace("\\", "/"))
        if new_ext and not new_ext.startswith("."):
            new_ext = "." + new_ext
        return stem + new_ext

    def fn_format(template: str, *args: Any, **kwargs: Any) -> str:
        return template.format(*args, **kwargs)

    def fn_sha256_str(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def fn_platform_os() -> str:
        return platform_info.os_name

    def fn_platform_arch() -> str:
        return platform_info.arch

    def fn_select(mapping: dict[str, Any], default: Any = None) -> Any:
        key = platform_info.os_name
        if key in mapping:
            return mapping[key]
        arch_key = f"{platform_info.os_name}-{platform_info.arch}"
        if arch_key in mapping:
            return mapping[arch_key]
        if "default" in mapping:
            return mapping["default"]
        return default

    def fn_assert_eq(actual: Any, expected: Any, message: str = "Assertion failed") -> bool:
        if actual != expected:
            raise ValueError(f"{message}: expected {expected!r}, got {actual!r}")
        return True

    def fn_fail(message: str = "Build file assertion failed") -> None:
        raise ValueError(message)

    raw_fns: dict[str, Callable[..., Any]] = {
        "glob": fn_glob,
        "len": fn_len,
        "str": fn_str,
        "int": fn_int,
        "range": fn_range,
        "sorted": fn_sorted,
        "unique": fn_unique,
        "flatten": fn_flatten,
        "enumerate": fn_enumerate,
        "zip": fn_zip,
        "map": fn_map,
        "filter": fn_filter,
        "path_join": fn_path_join,
        "basename": fn_basename,
        "dirname": fn_dirname,
        "ext": fn_ext,
        "replace_ext": fn_replace_ext,
        "format": fn_format,
        "sha256_str": fn_sha256_str,
        "platform_os": fn_platform_os,
        "platform_arch": fn_platform_arch,
        "select": fn_select,
        "assert_eq": fn_assert_eq,
        "fail": fn_fail,
    }
    return {name: BuiltinFn(name, fn) for name, fn in raw_fns.items()}

