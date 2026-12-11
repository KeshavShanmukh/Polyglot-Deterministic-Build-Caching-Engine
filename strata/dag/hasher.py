"""Deterministic ActionKey computation over command, env, inputs, and upstream artifacts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Mapping

from strata.cas.digest import StatCache
from strata.core.errors import ValidationError
from strata.core.types import ActionKey, ActionResult, Digest, PlatformInfo, TargetSpec


class ActionKeyBuilder:
    """Computes cryptographic ActionKeys incorporating input content and upstream outputs."""

    KEY_SCHEMA_VERSION = 1

    def __init__(
        self,
        workspace_root: Path,
        stat_cache: StatCache,
        *,
        platform_info: PlatformInfo | None = None,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.stat_cache = stat_cache
        self.platform_info = platform_info or PlatformInfo.current()

    def compute_key(
        self,
        spec: TargetSpec,
        upstream_results: Mapping[str, ActionResult],
    ) -> tuple[ActionKey, dict[str, Digest]]:
        """Compute deterministic ActionKey and return resolved source file digests."""
        pkg_dir = self.workspace_root / spec.id.package if spec.id.package else self.workspace_root

        src_digests: dict[str, Digest] = {}
        for rel in sorted(spec.srcs):
            src_path = (pkg_dir / rel).resolve()
            if not src_path.is_file():
                raise ValidationError(f"Source file '{rel}' missing for target '{spec.id.canonical}'")
            src_digests[rel] = self.stat_cache.get_or_hash(src_path)

        tool_digests: dict[str, Digest] = {}
        for rel in sorted(spec.tools):
            tool_path = (pkg_dir / rel).resolve()
            if tool_path.is_file():
                tool_digests[rel] = self.stat_cache.get_or_hash(tool_path)

        upstream_payload: list[dict[str, object]] = []
        for dep in sorted(spec.deps, key=lambda d: d.canonical):
            dep_key = dep.canonical
            dep_res = upstream_results.get(dep_key)
            if dep_res is None:
                raise RuntimeError(f"Missing upstream ActionResult for '{dep_key}' while hashing '{spec.id.canonical}'")
            upstream_payload.append(
                {
                    "target": dep_key,
                    "outputs": [
                        {
                            "path": art.rel_path,
                            "sha256": art.digest.hex_digest,
                            "size": art.digest.size_bytes,
                            "exec": art.executable,
                        }
                        for art in sorted(dep_res.outputs, key=lambda a: a.rel_path)
                    ],
                }
            )

        canonical_record = {
            "schema": self.KEY_SCHEMA_VERSION,
            "target": spec.id.canonical,
            "rule": spec.rule_name,
            "platform": self.platform_info.fingerprint(),
            "command": list(spec.command),
            "env": [[k, v] for k, v in sorted(spec.env)],
            "outs": sorted(spec.outs),
            "deterministic": spec.deterministic,
            "srcs": {k: d.hex_digest for k, d in sorted(src_digests.items())},
            "tools": {k: d.hex_digest for k, d in sorted(tool_digests.items())},
            "upstream": upstream_payload,
        }
        encoded = json.dumps(canonical_record, separators=(",", ":"), sort_keys=True).encode("utf-8")
        digest_hex = hashlib.sha256(encoded).hexdigest()
        return ActionKey(hex_digest=digest_hex, target_id=spec.id.canonical), src_digests

