"""Shared pieces of the as-is data model register (MODEL-ASIS-1): type vocabulary, deterministic YAML, counts.

Stdlib only: the ERP extractor runs inside the ERP image, where the contracts are mounted read-only.
Every extractor (ERP, CRM, EDS) builds a list of table dicts and calls `render`; the output is byte-stable for the same
input (no timestamps, sorted tables, columns in declaration order).

Table dict: name, kind (table | through | history | view), origin (project | third_party), source (model path),
extra (ordered dict of system-specific attributes), columns, constraints, indexes.
Column dict: name, type (common vocabulary), native, null, pk, default, db_default, fk, choices, extra.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
VOCABULARY = (
    "string(n)", "text", "int", "bigint", "decimal(p,s)", "bool", "date", "datetime_tz", "uuid", "json", "file", "enum",
    "datetime", "time", "interval", "float", "binary", "ip", "vector(n)", "tsvector", "array", "other",
)  # fmt: skip

_PARAM = re.compile(r"^([a-z ]+?)\s*(?:\(([^)]*)\))?$")


def normalise_native(native: str) -> str:
    """Map a PostgreSQL native type name onto the common vocabulary."""
    raw = native.strip().lower()
    if raw.endswith("[]") or raw.startswith("array"):
        return "array"
    match = _PARAM.match(raw)
    if not match:
        return "other"
    base, params = match.group(1).strip(), match.group(2)
    args = ",".join(p.strip() for p in params.split(",")) if params else ""
    if base in ("varchar", "character varying", "char", "character", "bpchar"):
        return f"string({args})" if args else "string"
    if base in ("text", "citext"):
        return "text"
    if base in ("smallint", "integer", "int", "int2", "int4", "serial", "smallserial"):
        return "int"
    if base in ("bigint", "int8", "bigserial"):
        return "bigint"
    if base in ("numeric", "decimal"):
        return f"decimal({args})" if args else "decimal"
    if base in ("boolean", "bool"):
        return "bool"
    if base == "date":
        return "date"
    if base in ("timestamp with time zone", "timestamptz"):
        return "datetime_tz"
    if base in ("timestamp", "timestamp without time zone"):
        return "datetime"
    if base in ("time", "time without time zone", "time with time zone"):
        return "time"
    if base == "interval":
        return "interval"
    if base == "uuid":
        return "uuid"
    if base in ("json", "jsonb"):
        return "json"
    if base in ("double precision", "real", "float", "float4", "float8"):
        return "float"
    if base == "bytea":
        return "binary"
    if base in ("inet", "cidr"):
        return "ip"
    if base == "tsvector":
        return "tsvector"
    if base in ("vector", "halfvec"):
        return f"vector({args})" if args else "vector"
    return "other"


def _flow(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


def _compact(mapping: dict[str, Any]) -> dict[str, Any]:
    """Drop keys with None / empty values so that the line carries only what is set; `null` and `pk` stay explicit."""
    return {k: v for k, v in mapping.items() if v is not None and v != [] and v != {}}


def _col(col: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"name": col["name"], "type": col["type"], "native": col["native"], "null": bool(col["null"])}
    if col.get("pk"):
        out["pk"] = True
    for key in ("default", "db_default", "fk", "choices"):
        if col.get(key) not in (None, [], {}):
            out[key] = col[key]
    for key, value in (col.get("extra") or {}).items():
        if value not in (None, [], {}, False):
            out[key] = value
    return out


def counts(tables: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "tables": sum(1 for t in tables if t.get("kind") != "view"),
        "views": sum(1 for t in tables if t.get("kind") == "view"),
        "columns": sum(len(t["columns"]) for t in tables),
        "foreign_keys": sum(1 for t in tables for c in t["columns"] if c.get("fk")),
        "constraints": sum(len(t["constraints"]) for t in tables),
        "indexes": sum(len(t["indexes"]) for t in tables),
    }


def render(system: str, source: str, tables: list[dict[str, Any]]) -> str:
    """Deterministic YAML: one line per column, constraint and index; tables sorted by name."""
    tables = sorted(tables, key=lambda t: t["name"])
    lines = [
        f"# As-is data model of {system.upper()}, generated from code; do not edit (see ../README.md).",
        f"schema_version: {SCHEMA_VERSION}",
        f"system: {system}",
        f"source: {json.dumps(source)}",
        f"counts: {_flow(counts(tables))}",
        "tables:",
    ]
    for table in tables:
        lines.append(f"  - name: {json.dumps(table['name'])}")
        for key in ("kind", "origin", "source"):
            if table.get(key):
                lines.append(f"    {key}: {json.dumps(table[key])}")
        for key, value in (table.get("extra") or {}).items():
            if value not in (None, [], {}):
                lines.append(f"    {key}: {_flow(value)}")
        lines.append("    columns:")
        lines += [f"      - {_flow(_col(c))}" for c in table["columns"]]
        for key in ("constraints", "indexes"):
            if table[key]:
                lines.append(f"    {key}:")
                lines += [f"      - {_flow(_compact(item))}" for item in table[key]]
    return "\n".join(lines) + "\n"


def parse_counts(path: Path) -> dict[str, int]:
    """Read the `counts:` header line back from a rendered register (for summary.json)."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("counts: "):
            return json.loads(line[len("counts: ") :])
    raise ValueError(f"{path}: no counts header")


def write_or_check(text: str, target: Path, check: bool, label: str) -> int:
    """`--check`: compare byte-for-byte with the committed file; otherwise (re)write it. Returns a process exit code."""
    if check:
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if current != text:
            print(f"{label}: {target} is stale, regenerate it (make data-model) and commit")
            return 1
        print(f"{label}: {target} is up to date")
        return 0
    target.write_text(text, encoding="utf-8")
    print(f"{label}: wrote {target}")
    return 0
