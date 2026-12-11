"""Immutable domain types shared across DSL, DAG, CAS, and Sandbox layers."""

from __future__ import annotations

import os
import platform
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Optional, Tuple


class CacheHitKind(str, Enum):
    """Indicates how a target's result was obtained during a build."""

    MISS = "miss"
    ACTION_CACHE = "action_cache"
    LOCAL_UNCHANGED = "local_unchanged"


@dataclass(frozen=True, slots=True)
class Digest:
    """Content-addressable cryptographic digest (SHA-256 hex + byte size)."""

    algorithm: str
    hex_digest: str
    size_bytes: int

    def __post_init__(self) -> None:
        if self.algorithm != "sha256":
            raise ValueError(f"Unsupported digest algorithm: {self.algorithm}")
        if len(self.hex_digest) != 64:
            raise ValueError(f"Invalid SHA-256 hex length: {len(self.hex_digest)}")

    @property
    def short(self) -> str:
        """Return abbreviated 12-character digest prefix for display."""
        return self.hex_digest[:12]

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "hex_digest": self.hex_digest,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Digest:
        return cls(
            algorithm=str(data["algorithm"]),
            hex_digest=str(data["hex_digest"]),
            size_bytes=int(data["size_bytes"]),
        )


@dataclass(frozen=True, slots=True)
class ActionKey:
    """Unique deterministic key identifying a build action and all its inputs."""

    hex_digest: str
    target_id: str

    @property
    def short(self) -> str:
        return self.hex_digest[:12]


@dataclass(frozen=True, slots=True)
class TargetId:
    """Canonical build target identifier of the form '//package/path:name'."""

    package: str
    name: str

    @classmethod
    def parse(cls, raw: str, current_package: str = "") -> TargetId:
        """Parse a canonical or relative target label into a TargetId."""
        text = raw.strip()
        if not text:
            raise ValueError("Target label cannot be empty")
        if text.startswith(":"):
            name = text[1:]
            if not name:
                raise ValueError(f"Missing target name in label '{raw}'")
            return cls(package=current_package, name=name)
        if text.startswith("//"):
            body = text[2:]
            if ":" in body:
                pkg, name = body.split(":", 1)
                if not name:
                    raise ValueError(f"Missing target name in label '{raw}'")
                return cls(package=pkg.strip("/"), name=name)
            pkg = body.strip("/")
            name = pkg.rsplit("/", 1)[-1] if pkg else "root"
            return cls(package=pkg, name=name)
        if ":" in text:
            pkg, name = text.split(":", 1)
            return cls(package=pkg.strip("/"), name=name)
        return cls(package=current_package, name=text)

    @property
    def canonical(self) -> str:
        """Return canonical '//pkg:name' representation."""
        return f"//{self.package}:{self.name}"

    def __str__(self) -> str:
        return self.canonical


@dataclass(frozen=True, slots=True)
class ResourceSpec:
    """Execution resource requirements and isolation settings for a target."""

    cpu_slots: int = 1
    memory_mb: int = 512
    timeout_seconds: float = 120.0
    exclusive_lock: Optional[str] = None
    allow_undeclared_outputs: bool = False

    def __post_init__(self) -> None:
        if self.cpu_slots < 1:
            raise ValueError("cpu_slots must be >= 1")
        if self.memory_mb < 16:
            raise ValueError("memory_mb must be >= 16")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be > 0")


@dataclass(frozen=True, slots=True)
class PlatformInfo:
    """Normalized host platform descriptor included in action cache keys."""

    os_name: str
    arch: str
    pointer_bits: int

    @classmethod
    def current(cls) -> PlatformInfo:
        sys_name = platform.system().lower()
        if sys_name.startswith("win"):
            os_name = "windows"
        elif sys_name == "darwin":
            os_name = "macos"
        else:
            os_name = "linux"
        machine = platform.machine().lower()
        arch_map = {
            "amd64": "x86_64",
            "x86_64": "x86_64",
            "arm64": "aarch64",
            "aarch64": "aarch64",
            "i386": "x86",
            "x86": "x86",
        }
        arch = arch_map.get(machine, machine or "unknown")
        bits = 64 if ("64" in arch or os.name == "nt" and "64" in platform.architecture()[0]) else 32
        return cls(os_name=os_name, arch=arch, pointer_bits=bits)

    def fingerprint(self) -> str:
        return f"{self.os_name}-{self.arch}-{self.pointer_bits}"


@dataclass(frozen=True, slots=True)
class RuleSpec:
    """Normalized custom rule template declared in a BUILD.strata file."""

    name: str
    command: Tuple[str, ...]
    env: Tuple[Tuple[str, str], ...] = ()
    resources: ResourceSpec = field(default_factory=ResourceSpec)
    toolchain: Optional[str] = None
    deterministic: bool = True
    doc: str = ""


@dataclass(frozen=True, slots=True)
class TargetSpec:
    """Fully evaluated, immutable build target ready for DAG construction."""

    id: TargetId
    rule_name: str
    srcs: Tuple[str, ...]
    outs: Tuple[str, ...]
    deps: Tuple[TargetId, ...]
    command: Tuple[str, ...]
    env: Tuple[Tuple[str, str], ...] = ()
    tools: Tuple[str, ...] = ()
    tags: Tuple[str, ...] = ()
    resources: ResourceSpec = field(default_factory=ResourceSpec)
    cacheable: bool = True
    deterministic: bool = True
    source_file: str = ""
    source_line: int = 0
    visibility: Tuple[str, ...] = ("public",)


@dataclass(frozen=True, slots=True)
class OutputArtifact:
    """Materialized output artifact tracked by the CAS."""

    rel_path: str
    digest: Digest
    executable: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "digest": self.digest.to_dict(),
            "executable": self.executable,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OutputArtifact:
        return cls(
            rel_path=str(data["rel_path"]),
            digest=Digest.from_dict(data["digest"]),
            executable=bool(data.get("executable", False)),
        )


@dataclass(frozen=True, slots=True)
class ActionResult:
    """Cached or freshly executed outcome of a single build target."""

    action_key: str
    target_id: str
    exit_code: int
    outputs: Tuple[OutputArtifact, ...]
    stdout_digest: Optional[Digest] = None
    stderr_digest: Optional[Digest] = None
    duration_ms: float = 0.0
    cache_hit: CacheHitKind = CacheHitKind.MISS
    sandbox_dir: str = ""
    worker_id: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_key": self.action_key,
            "target_id": self.target_id,
            "exit_code": self.exit_code,
            "outputs": [o.to_dict() for o in self.outputs],
            "stdout_digest": self.stdout_digest.to_dict() if self.stdout_digest else None,
            "stderr_digest": self.stderr_digest.to_dict() if self.stderr_digest else None,
            "duration_ms": round(self.duration_ms, 3),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, cache_hit: CacheHitKind = CacheHitKind.ACTION_CACHE) -> ActionResult:
        stdout_raw = data.get("stdout_digest")
        stderr_raw = data.get("stderr_digest")
        return cls(
            action_key=str(data["action_key"]),
            target_id=str(data["target_id"]),
            exit_code=int(data["exit_code"]),
            outputs=tuple(OutputArtifact.from_dict(item) for item in data.get("outputs", ())),
            stdout_digest=Digest.from_dict(stdout_raw) if stdout_raw else None,
            stderr_digest=Digest.from_dict(stderr_raw) if stderr_raw else None,
            duration_ms=float(data.get("duration_ms", 0.0)),
            cache_hit=cache_hit,
        )


@dataclass(frozen=True, slots=True)
class ExecutionStats:
    """Aggregated timing and cache telemetry for a completed build."""

    total_targets: int
    executed_targets: int
    cached_targets: int
    failed_targets: int
    skipped_targets: int
    wall_time_ms: float
    critical_path_ms: float
    total_cpu_ms: float
    bytes_read_from_cas: int
    bytes_written_to_cas: int

    @property
    def cache_hit_ratio(self) -> float:
        if self.total_targets == 0:
            return 0.0
        return self.cached_targets / self.total_targets


@dataclass(frozen=True, slots=True)
class BuildSummary:
    """Final result returned by a Strata build invocation."""

    success: bool
    results: Mapping[str, ActionResult]
    stats: ExecutionStats
    errors: Tuple[str, ...] = ()
    trace_path: Optional[str] = None

