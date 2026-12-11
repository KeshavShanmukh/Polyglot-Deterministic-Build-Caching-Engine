"""Built-in polyglot packaging adapters built on deterministic CAS outputs."""

from __future__ import annotations

import io
import stat
import zipfile
from pathlib import Path
from typing import Iterable, Mapping

from strata.cas.digest import hash_file
from strata.core.types import ActionResult, Digest

_ZIP_FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)


def build_reproducible_zipapp(
    source_files: Iterable[tuple[str, Path]],
    dest_pyz: Path,
    *,
    entry_point: str,
    shebang: str = "#!/usr/bin/env python3",
) -> Digest:
    """Package Python modules into a deterministic executable `.pyz` zipapp."""
    dest_pyz.parent.mkdir(parents=True, exist_ok=True)
    sorted_files = sorted(((arc.replace("\\", "/").lstrip("/"), p.resolve()) for arc, p in source_files), key=lambda x: x[0])

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc_name, src_path in sorted_files:
            zinfo = zipfile.ZipInfo(filename=arc_name, date_time=_ZIP_FIXED_DATE_TIME)
            zinfo.external_attr = (stat.S_IFREG | 0o644) << 16
            zf.writestr(zinfo, src_path.read_bytes())

        main_code = _render_zipapp_main(entry_point).encode("utf-8")
        main_info = zipfile.ZipInfo(filename="__main__.py", date_time=_ZIP_FIXED_DATE_TIME)
        main_info.external_attr = (stat.S_IFREG | 0o644) << 16
        zf.writestr(main_info, main_code)

    payload = f"{shebang}\n".encode("utf-8") + zip_buf.getvalue()
    dest_pyz.write_bytes(payload)
    try:
        import os

        if os.name != "nt":
            os.chmod(dest_pyz, 0o755)
    except OSError:
        pass
    return hash_file(dest_pyz)


def collect_target_outputs(
    results: Mapping[str, ActionResult],
    output_dir: Path,
) -> list[tuple[str, Path]]:
    """Map materialized target outputs into deterministic archive entries."""
    entries: list[tuple[str, Path]] = []
    for tid in sorted(results):
        res = results[tid]
        pkg = tid[2:].split(":", 1)[0]
        for art in res.outputs:
            disk = (output_dir / pkg / art.rel_path) if pkg else (output_dir / art.rel_path)
            arc = f"{pkg}/{art.rel_path}" if pkg else art.rel_path
            if disk.is_file():
                entries.append((arc, disk))
    return entries


def _render_zipapp_main(entry_point: str) -> str:
    if ":" not in entry_point:
        raise ValueError(f"ZipApp entry_point must be 'module:callable', got {entry_point!r}")
    mod_name, fn_name = entry_point.split(":", 1)
    return (
        "import sys\n"
        f"from {mod_name} import {fn_name}\n\n"
        "if __name__ == '__main__':\n"
        f"    raise SystemExit({fn_name}())\n"
    )

