"""Deterministic environment sanitization and toolchain binary resolution."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Iterable

_WINDOWS_ESSENTIAL_VARS = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)


def build_sandbox_env(
    *,
    sandbox_root: Path,
    extra_env: Iterable[tuple[str, str]] = (),
) -> dict[str, str]:
    """Construct a minimal, deterministic process environment for sandboxed actions."""
    home_dir = (sandbox_root / "home").resolve()
    tmp_dir = (sandbox_root / "tmp").resolve()
    home_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    env: dict[str, str] = {}

    if os.name == "nt":
        for var in _WINDOWS_ESSENTIAL_VARS:
            if var in os.environ:
                env[var] = os.environ[var]
        # Minimal deterministic PATH containing Python interpreter dir and System32
        sys_root = os.environ.get("SystemRoot", r"C:\Windows")
        path_parts = [
            str(Path(sys.executable).parent),
            str(Path(sys_root) / "System32"),
            str(Path(sys_root)),
        ]
        env["PATH"] = os.pathsep.join(path_parts)
    else:
        env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), "/usr/bin", "/bin"])

    # Deterministic cross-platform normalization
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["TZ"] = "UTC"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["SOURCE_DATE_EPOCH"] = "0"
    env["HOME"] = str(home_dir)
    env["USERPROFILE"] = str(home_dir)
    env["TMPDIR"] = str(tmp_dir)
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    env["STRATA_SANDBOX"] = "1"

    for key, val in extra_env:
        env[str(key)] = str(val)

    return env


def resolve_executable(cmd0: str, work_dir: Path) -> str:
    """Resolve an executable safely without relying on ambient PATH mutations."""
    if cmd0 in ("python", "python3"):
        return sys.executable

    candidate = Path(cmd0)
    if candidate.is_file():
        return str(candidate.resolve())

    staged = work_dir / cmd0
    if staged.is_file():
        return str(staged.resolve())

    located = shutil.which(cmd0)
    if located is not None:
        return located

    return cmd0

