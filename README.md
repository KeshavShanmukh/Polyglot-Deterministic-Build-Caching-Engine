# Strata: Polyglot Deterministic Build & Caching Engine

Pure Python 3.12 standard-library build engine featuring zero external APIs or third-party dependencies.

## Subsystems
1. **Custom Build-File DSL (`strata/dsl/`)** — Lexer, recursive-descent/Pratt parser, AST formatter, step-budgeted deterministic evaluator, module imports, custom `rule` templates, and static target/visibility validator.
2. **DAG Scheduler & Query Engine (`strata/dag/`)** — 3-color cycle detection, critical-path bottom-level prioritization, resource-aware parallel execution (`cpu_slots`, `memory_mb`, `exclusive_lock`), deterministic `ActionKey` Merkle hashing, and Graphviz/path queries (`deps`, `rdeps`, `somepath`, `allpaths`).
3. **Content-Addressable Local Storage (`strata/cas/`)** — Streaming SHA-256 blob store with zlib compression, atomic writes, read-only blob protection, stat-cache sidecar index, persistent Action Cache, `fsck`, and mark-and-sweep + LRU garbage collector.
4. **Hermetic Sandboxing Runner (`strata/sandbox/`)** — Sanitized process environment (`LC_ALL=C`, `TZ=UTC`, `PYTHONHASHSEED=0`, `SOURCE_DATE_EPOCH=0`), isolated staging directories with read-only inputs, undeclared-output auditing, input-immutability verification, process-tree timeout cleanup, and `--verify-determinism` double-run checking.

## Quick Start

```powershell
# Run full test suite
python -m unittest discover -s tests -v

# Build the polyglot Python + Node.js example project
python -m strata -C examples/polyglot build --verify-determinism

# Rebuild immediately to observe 100% CAS action cache hits
python -m strata -C examples/polyglot build

# Query critical path & export DOT graph
python -m strata -C examples/polyglot query critical-path
python -m strata -C examples/polyglot graph
```

