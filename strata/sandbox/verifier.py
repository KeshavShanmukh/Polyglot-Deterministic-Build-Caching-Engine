"""Hermeticity auditor, output collector, and determinism verifier."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from strata.cas.blob_store import BlobStore
from strata.cas.digest import hash_file, is_executable
from strata.core.errors import SandboxViolationError
from strata.core.types import OutputArtifact, TargetSpec
from strata.sandbox.staging import SandboxWorkspace


@dataclass(frozen=True, slots=True)
class SandboxAuditReport:
    """Audit result verifying sandbox output completeness and input immutability."""

    outputs: tuple[OutputArtifact, ...]
    undeclared_files: tuple[str, ...]
    mutated_inputs: tuple[str, ...]


def verify_and_collect_outputs(
    *,
    spec: TargetSpec,
    sandbox: SandboxWorkspace,
    blob_store: BlobStore,
    strict: bool = True,
) -> SandboxAuditReport:
    """Verify sandbox invariants and store all declared output artifacts into CAS."""
    work_resolved = sandbox.work_dir.resolve()
    declared_set = {Path(o.replace("\\", "/")).as_posix().lstrip("/") for o in spec.outs}

    # 1. Verify no staged inputs were mutated
    mutated_inputs: list[str] = []
    for rel_posix, expected_digest in sandbox.staged_input_digests.items():
        if rel_posix in declared_set:
            continue
        p = work_resolved / rel_posix
        if not p.is_file() or hash_file(p).hex_digest != expected_digest.hex_digest:
            mutated_inputs.append(rel_posix)

    if mutated_inputs and strict:
        raise SandboxViolationError(
            f"Target '{spec.id.canonical}' mutated read-only input(s): {', '.join(mutated_inputs)}",
            hint="Actions must write to declared output paths rather than modifying staged inputs.",
        )

    # 2. Verify and store every declared output
    artifacts: list[OutputArtifact] = []
    for out_rel in sorted(spec.outs):
        norm_rel = out_rel.replace("\\", "/").lstrip("/")
        out_path = (work_resolved / norm_rel).resolve()
        if not out_path.is_relative_to(work_resolved):
            raise SandboxViolationError(f"Declared output '{out_rel}' escapes sandbox directory")
        if out_path.is_symlink():
            raise SandboxViolationError(f"Output '{out_rel}' cannot be a symlink in strict hermetic mode")
        if not out_path.is_file():
            raise SandboxViolationError(
                f"Target '{spec.id.canonical}' did not produce declared output '{norm_rel}'",
                hint="Check the target command and declared 'outs' list.",
            )
        digest = blob_store.put_file(out_path)
        artifacts.append(
            OutputArtifact(
                rel_path=norm_rel,
                digest=digest,
                executable=is_executable(out_path),
            )
        )

    # 3. Detect undeclared outputs written inside sandbox work_dir
    undeclared: list[str] = []
    for p in sorted(work_resolved.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(work_resolved).as_posix()
        if rel in declared_set or rel in sandbox.staged_input_digests:
            continue
        undeclared.append(rel)

    if undeclared and strict and not spec.resources.allow_undeclared_outputs:
        raise SandboxViolationError(
            f"Target '{spec.id.canonical}' wrote undeclared file(s) inside sandbox: {', '.join(undeclared[:8])}",
            hint="Add all generated files to 'outs' or clean temporary files inside $TMPDIR.",
        )

    return SandboxAuditReport(
        outputs=tuple(artifacts),
        undeclared_files=tuple(undeclared),
        mutated_inputs=tuple(mutated_inputs),
    )

