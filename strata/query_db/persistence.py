"""Persistence layer saving and restoring QueryDatabase inputs and memos."""

from __future__ import annotations

import json
import os
import zlib
from pathlib import Path
from typing import Any

from strata.query_db.database import QueryDatabase
from strata.query_db.revision import DependencyEdge, Durability, Revision

_SNAPSHOT_SCHEMA = 1


def save_snapshot(db: QueryDatabase, path: Path, *, compress: bool = True) -> None:
    """Atomically save QueryDatabase state (revisions, JSON-safe inputs, and memos) to disk."""
    inputs_payload: dict[str, list[dict[str, Any]]] = {}
    for tbl_name, entries in db.tables.all_inputs().items():
        rows: list[dict[str, Any]] = []
        for key, entry in sorted(entries.items(), key=lambda kv: repr(kv[0])):
            if not _is_json_roundtrip_safe(key) or not _is_json_roundtrip_safe(entry.value):
                continue
            rows.append(
                {
                    "key": key,
                    "value": entry.value,
                    "digest": entry.value_digest,
                    "changed_at": int(entry.changed_at),
                    "durability": int(entry.durability),
                }
            )
        inputs_payload[tbl_name] = rows

    memos_payload: dict[str, list[dict[str, Any]]] = {}
    for tbl_name, entries in db.tables.all_memos().items():
        rows = []
        for key, entry in sorted(entries.items(), key=lambda kv: repr(kv[0])):
            if not _is_json_roundtrip_safe(key) or not _is_json_roundtrip_safe(entry.value):
                continue
            if any(not _is_json_roundtrip_safe(e.key) for e in entry.dependencies):
                continue
            rows.append(
                {
                    "key": key,
                    "value": entry.value,
                    "digest": entry.value_digest,
                    "verified_at": int(entry.verified_at),
                    "changed_at": int(entry.changed_at),
                    "durability": int(entry.durability),
                    "dependencies": [
                        {
                            "table_name": d.table_name,
                            "key": d.key,
                            "is_input": d.is_input,
                            "changed_at": int(d.changed_at),
                        }
                        for d in entry.dependencies
                    ],
                }
            )
        memos_payload[tbl_name] = rows

    doc = {
        "schema": _SNAPSHOT_SCHEMA,
        "revisions": db.revisions.snapshot_state(),
        "inputs": inputs_payload,
        "memos": memos_payload,
    }
    raw_bytes = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload = (b"QDBZ1" + zlib.compress(raw_bytes, level=6)) if compress else (b"QDBR1" + raw_bytes)

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".qdb.tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, path)


def load_snapshot(db: QueryDatabase, path: Path) -> bool:
    """Restore persisted QueryDatabase snapshot into db; returns False if missing/corrupt."""
    if not path.is_file():
        return False
    raw = path.read_bytes()
    try:
        if raw.startswith(b"QDBZ1"):
            doc = json.loads(zlib.decompress(raw[5:]).decode("utf-8"))
        elif raw.startswith(b"QDBR1"):
            doc = json.loads(raw[5:].decode("utf-8"))
        else:
            return False
    except (zlib.error, UnicodeDecodeError, json.JSONDecodeError):
        return False

    if not isinstance(doc, dict) or doc.get("schema") != _SNAPSHOT_SCHEMA:
        return False

    rev_state = doc.get("revisions")
    if isinstance(rev_state, dict):
        db.revisions.restore_state(rev_state)

    for tbl_name, rows in doc.get("inputs", {}).items():
        db.define_input(str(tbl_name))
        for row in rows:
            db.tables.set_input(
                str(tbl_name),
                row["key"],
                row["value"],
                revision=Revision(int(row["changed_at"])),
                durability=Durability(int(row["durability"])),
            )

    for tbl_name, rows in doc.get("memos", {}).items():
        db.tables.register_query_table(str(tbl_name))
        for row in rows:
            deps = tuple(
                DependencyEdge(
                    table_name=str(d["table_name"]),
                    key=d["key"],
                    is_input=bool(d["is_input"]),
                    changed_at=Revision(int(d["changed_at"])),
                )
                for d in row.get("dependencies", ())
            )
            entry, _ = db.tables.store_memo(
                str(tbl_name),
                row["key"],
                value=row["value"],
                verified_at=Revision(int(row["verified_at"])),
                durability=Durability(int(row["durability"])),
                dependencies=deps,
            )
            entry.changed_at = Revision(int(row["changed_at"]))
    return True


def _is_json_roundtrip_safe(val: Any) -> bool:
    if val is None or isinstance(val, (bool, int, float, str)):
        return True
    if isinstance(val, list):
        return all(_is_json_roundtrip_safe(item) for item in val)
    if isinstance(val, dict):
        return all(isinstance(k, str) and _is_json_roundtrip_safe(v) for k, v in val.items())
    return False
