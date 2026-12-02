"""Type vocabulary and deterministic rendering of the as-is data model register (MODEL-ASIS-1)."""

from __future__ import annotations

import json
import sys

import pytest
from contracts_events import CONTRACTS

sys.path.insert(0, str(CONTRACTS / "scripts"))

from data_model_common import VOCABULARY, counts, normalise_native, parse_counts, render  # noqa: E402
from data_model_summary import AS_IS, SYSTEMS, build  # noqa: E402


@pytest.mark.parametrize(
    ("native", "expected"),
    [
        ("varchar(255)", "string(255)"),
        ("character varying(20)", "string(20)"),
        ("VARCHAR(40)", "string(40)"),
        ("text", "text"),
        ("integer", "int"),
        ("BIGINT", "bigint"),
        ("numeric(12, 2)", "decimal(12,2)"),
        ("boolean", "bool"),
        ("date", "date"),
        ("timestamp with time zone", "datetime_tz"),
        ("TIMESTAMP WITH TIME ZONE", "datetime_tz"),
        ("timestamp without time zone", "datetime"),
        ("uuid", "uuid"),
        ("jsonb", "json"),
        ("vector(1024)", "vector(1024)"),
        ("TSVECTOR", "tsvector"),
        ("text[]", "array"),
        ("geometry", "other"),
    ],
)
def test_native_types_map_to_the_vocabulary(native, expected):
    assert normalise_native(native) == expected


def test_vocabulary_is_small_and_closed():
    assert len(VOCABULARY) <= 24


def _table(name: str, cols: int) -> dict:
    columns = [{"name": f"c{i}", "type": "int", "native": "integer", "null": False, "pk": i == 0} for i in range(cols)]
    return {"name": name, "kind": "table", "origin": "project", "extra": {"model": name}, "columns": columns,
            "constraints": [], "indexes": []}  # fmt: skip


def test_render_is_deterministic_sorted_and_one_line_per_column():
    tables = [_table("b", 2), _table("a", 3)]
    first, second = render("x", "src", tables), render("x", "src", list(reversed(tables)))
    assert first == second
    lines = first.splitlines()
    assert [ln for ln in lines if ln.startswith("  - name:")] == ['  - name: "a"', '  - name: "b"']
    assert sum(ln.startswith("      - {") for ln in lines) == 5
    assert counts(tables)["columns"] == 5


def test_registers_are_valid_flow_yaml_and_summary_matches_them():
    yaml = pytest.importorskip("yaml")
    for system in SYSTEMS:
        path = AS_IS / f"{system}.tables.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["system"] == system
        header = parse_counts(path)
        assert header["tables"] == sum(1 for t in data["tables"] if t["kind"] != "view")
        assert header["columns"] == sum(len(t["columns"]) for t in data["tables"])
        known = {v.split("(")[0] for v in VOCABULARY}
        assert all(c["type"].split("(")[0] in known for t in data["tables"] for c in t["columns"])
    assert (AS_IS / "summary.json").read_text(encoding="utf-8") == build()
    tables = sum(parse_counts(AS_IS / f"{s}.tables.yaml")["tables"] for s in SYSTEMS)
    assert json.loads(build())["total"]["tables"] == tables
