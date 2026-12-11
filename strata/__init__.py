"""Strata: Polyglot Deterministic Build & Caching Engine.

Pure standard-library implementation containing:
- Custom build-file DSL lexer, parser, evaluator, and validator
- Directed Acyclic Graph (DAG) scheduler with critical-path prioritization
- Content-Addressable Local Storage (CAS) with Merkle trees and GC
- Hermetic sandboxing execution runner with determinism verification
"""

__version__ = "0.1.0"
__all__ = ["__version__"]

