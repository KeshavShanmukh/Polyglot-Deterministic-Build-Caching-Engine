"""Static semantic validation for evaluated Strata build targets."""

from __future__ import annotations

import posixpath
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping

from strata.core.errors import SourceSpan, ValidationError
from strata.core.types import TargetSpec


def validate_targets(
    targets: Mapping[str, TargetSpec],
    workspace_root: Path,
    *,
    verify_sources_exist: bool = True,
) -> None:
    """Validate target declarations, dependencies, output ownership, and visibility."""
    owner_by_output: dict[str, str] = {}

    for tid, spec in targets.items():
        span = SourceSpan(spec.source_file or "<unknown>", max(1, spec.source_line), 1, max(1, spec.source_line), 1)
        _validate_paths_within_package(spec, span)

        for dep in spec.deps:
            dep_key = dep.canonical
            if dep_key not in targets:
                raise ValidationError(
                    f"Target '{tid}' depends on unknown target '{dep_key}'",
                    span=span,
                    hint="Verify the package path and target name in 'deps'.",
                )
            dep_spec = targets[dep_key]
            _validate_visibility(spec, dep_spec, span)

        if not spec.command and not spec.outs and not spec.deps:
            raise ValidationError(
                f"Target '{tid}' has neither command, outputs, nor dependencies",
                span=span,
            )

        for out_rel in spec.outs:
            pkg_rel = _package_relative_path(spec.id.package, out_rel)
            if pkg_rel in owner_by_output:
                other = owner_by_output[pkg_rel]
                raise ValidationError(
                    f"Output path '{pkg_rel}' is declared by both '{other}' and '{tid}'",
                    span=span,
                    hint="Each build output path must be owned by at most one target.",
                )
            owner_by_output[pkg_rel] = tid

        if verify_sources_exist:
            pkg_dir = workspace_root / spec.id.package if spec.id.package else workspace_root
            for src in spec.srcs:
                src_path = (pkg_dir / src).resolve()
                if not src_path.is_file():
                    raise ValidationError(
                        f"Missing source file '{src}' declared by target '{tid}'",
                        span=span,
                    )


def _package_relative_path(package: str, rel: str) -> str:
    clean = rel.replace("\\", "/").lstrip("/")
    if package:
        return posixpath.normpath(f"{package}/{clean}")
    return posixpath.normpath(clean)


def _validate_paths_within_package(spec: TargetSpec, span: SourceSpan) -> None:
    for group_name, paths in (("srcs", spec.srcs), ("outs", spec.outs), ("tools", spec.tools)):
        for raw in paths:
            norm = PurePosixPath(raw.replace("\\", "/"))
            if norm.is_absolute() or ".." in norm.parts:
                raise ValidationError(
                    f"Target '{spec.id.canonical}' has {group_name} path escaping package: {raw!r}",
                    span=span,
                    hint="All srcs, outs, and tools must be relative paths inside the workspace.",
                )


def _validate_visibility(consumer: TargetSpec, provider: TargetSpec, span: SourceSpan) -> None:
    vis = provider.visibility
    if not vis or "public" in vis:
        return
    if consumer.id.package == provider.id.package and "package" in vis:
        return
    if "private" in vis and consumer.id.package != provider.id.package:
        raise ValidationError(
            f"Target '{consumer.id.canonical}' cannot depend on private target '{provider.id.canonical}'",
            span=span,
        )
    allowed = {v.strip("/") for v in vis}
    pkg_label = f"//{consumer.id.package}".strip("/")
    if consumer.id.package in allowed or pkg_label in allowed or consumer.id.canonical in vis:
        return
    if consumer.id.package != provider.id.package:
        raise ValidationError(
            f"Target '{consumer.id.canonical}' lacks visibility to '{provider.id.canonical}' (visibility={list(vis)})",
            span=span,
        )

