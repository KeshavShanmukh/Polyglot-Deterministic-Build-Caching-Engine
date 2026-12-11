"""Hermetic sandboxing execution runner, staging, environment sanitization, and verifier."""

from strata.sandbox.env import build_sandbox_env, resolve_executable
from strata.sandbox.runner import SandboxRunner
from strata.sandbox.staging import SandboxWorkspace, stage_action_sandbox
from strata.sandbox.verifier import SandboxAuditReport, verify_and_collect_outputs

__all__ = [
    "SandboxAuditReport",
    "SandboxRunner",
    "SandboxWorkspace",
    "build_sandbox_env",
    "resolve_executable",
    "stage_action_sandbox",
    "verify_and_collect_outputs",
]

