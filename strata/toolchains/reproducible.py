"""Bit-for-bit reproducible `.tar.gz` and `.zip` archive builders."""

from __future__ import annotations

import gzip
import io
import os
import stat
import tarfile
import zipfile
from pathlib import Path
from typing import Iterable, Sequence

from strata.cas.digest import hash_file, is_executable
from strata.core.types import Digest

# Earliest valid DOS timestamp supported by ZIP specification: 1980-01-01 00:00:00
_ZIP_FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)


def create_reproducible_tar(
    entries: Iterable[tuple[str, Path]],
    dest_path: Path,
    *,
    gzip_compress: bool = True,
) -> Digest:
    """Create a deterministic tar (or tar.gz) archive with normalized metadata."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    sorted_entries = sorted(((arc.replace("\\", "/").lstrip("/"), p.resolve()) for arc, p in entries), key=lambda x: x[0])

    raw_tar_buf = io.BytesIO()
    with tarfile.open(fileobj=raw_tar_buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for arc_name, src_path in sorted_entries:
            data = src_path.read_bytes()
            info = tarfile.TarInfo(name=arc_name)
            info.size = len(data)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = "root"
            info.gname = "root"
            info.mode = 0o755 if is_executable(src_path) else 0o644
            tf.addfile(info, io.BytesIO(data))

    tar_bytes = raw_tar_buf.getvalue()
    if gzip_compress:
        with dest_path.open("wb") as raw_fh:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=0, compresslevel=6) as gz:
                gz.write(tar_bytes)
    else:
        dest_path.write_bytes(tar_bytes)

    return hash_file(dest_path)


def create_reproducible_zip(
    entries: Iterable[tuple[str, Path]],
    dest_path: Path,
    *,
    compress: bool = True,
) -> Digest:
    """Create a deterministic ZIP archive with sorted entries and fixed DOS timestamps."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    sorted_entries = sorted(((arc.replace("\\", "/").lstrip("/"), p.resolve()) for arc, p in entries), key=lambda x: x[0])
    compression = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED

    with zipfile.ZipFile(dest_path, mode="w", compression=compression) as zf:
        for arc_name, src_path in sorted_entries:
            zinfo = zipfile.ZipInfo(filename=arc_name, date_time=_ZIP_FIXED_DATE_TIME)
            zinfo.compress_type = compression
            perm = 0o755 if is_executable(src_path) else 0o644
            zinfo.external_attr = (stat.S_IFREG | perm) << 16
            zf.writestr(zinfo, src_path.read_bytes())

    return hash_file(dest_path)


def collect_directory_entries(root_dir: Path, *, prefix: str = "") -> list[tuple[str, Path]]:
    """Collect sorted (archive_rel_path, disk_path) pairs under root_dir."""
    root = root_dir.resolve()
    pairs: list[tuple[str, Path]] = []
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            arc = f"{prefix.strip('/')}/{rel}" if prefix.strip("/") else rel
            pairs.append((arc, p))
    return pairs

