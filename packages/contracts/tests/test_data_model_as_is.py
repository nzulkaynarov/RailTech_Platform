"""As-is реестр интерфейсов (MODEL-ASIS-2): nullable, $ref именем, составы как есть, детерминизм, полнота."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import data_model_as_is as dm
import pytest
import yaml
from contracts_events import event_types


def test_nullable_forms_unify() -> None:
    v30 = dm.describe({"type": "string", "nullable": True})
    v31_type = dm.describe({"type": ["string", "null"]})
    v31_any = dm.describe({"anyOf": [{"type": "string"}, {"type": "null"}]})
    assert v30 == v31_type == v31_any == {"type": "string", "nullable": True}


def test_ref_records_name_only() -> None:
    d = dm.describe({"$ref": "#/components/schemas/Company"})
    assert d == {"ref": "Company"}
    d = dm.describe({"$ref": "_defs.v1.json#/$defs/Lead"})
    assert d == {"ref": "Lead", "ref_file": "_defs.v1.json"}
    nullable_ref = dm.describe({"oneOf": [{"$ref": "#/components/schemas/A"}, {"type": "null"}]})
    assert nullable_ref == {"ref": "A", "nullable": True}


def test_composition_recorded_as_is() -> None:
    d = dm.describe(
        {"oneOf": [{"$ref": "#/components/schemas/A"}, {"type": "string"}], "discriminator": {"propertyName": "k"}}
    )
    assert d["oneOf"] == [{"ref": "A"}, {"type": "string"}]
    assert d["discriminator"] == "k"
    d = dm.describe({"allOf": [{"$ref": "#/components/schemas/A"}], "nullable": True})
    assert d == {"allOf": [{"ref": "A"}], "nullable": True}


def test_required_flag_per_property() -> None:
    d = dm.describe(
        {"type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}, "b": {"type": "string"}}}
    )
    assert d["properties"]["a"]["required"] is True
    assert d["properties"]["b"]["required"] is False


def test_field_attributes_recorded() -> None:
    d = dm.describe(
        {
            "type": "string",
            "maxLength": 12,
            "minLength": 2,
            "pattern": "^a+$",
            "description": "\nПервая строка\nвторая",
            "x-rt-note": {"k": 1},
        }
    )
    assert d["max_length"] == 12 and d["min_length"] == 2 and d["pattern"] == "^a+$"
    assert d["description"] == "Первая строка"
    assert d["x"] == {"x-rt-note": {"k": 1}}
    # поле с именем pattern — это поле, а не ограничение
    named = dm.describe({"type": "object", "properties": {"pattern": {"type": "string"}}})
    assert "pattern" in named["properties"] and "pattern" not in named


def test_used_by_follows_refs() -> None:
    doc = {
        "paths": {
            "/a": {
                "post": {
                    "operationId": "make_a",
                    "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/In"}}}},
                    "responses": {"200": {"$ref": "#/components/responses/Ok"}},
                }
            }
        },
        "components": {
            "responses": {"Ok": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Out"}}}}},
            "schemas": {
                "In": {"type": "object", "properties": {"inner": {"$ref": "#/components/schemas/Inner"}}},
                "Inner": {"type": "string"},
                "Out": {"type": "object"},
                "Unused": {"type": "object"},
            },
        },
    }
    usage = dm.used_by(doc, doc["components"]["schemas"], dm.collect_operations(doc))
    assert usage["In"] == {"request": ["make_a"], "response": []}
    assert usage["Inner"] == {"request": ["make_a"], "response": []}
    assert usage["Out"] == {"request": [], "response": ["make_a"]}
    assert usage["Unused"] == {"request": [], "response": []}


def test_counts_match_sources() -> None:
    files = dm.build()
    summary = dm.summary()["counts"]
    events = yaml.safe_load(files["events.yaml"])
    assert summary["event_types"] == len(event_types()) == len(events["events"])
    raw_schemas = raw_ops = raw_ids = raw_max = 0
    for p in sorted(dm.OPENAPI.glob("*.yaml")):
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        raw_schemas += len((doc.get("components") or {}).get("schemas") or {})
        for item in doc["paths"].values():
            ops = [item[m] for m in dm.HTTP_METHODS if m in item]
            raw_ops += len(ops)
            raw_ids += sum(1 for o in ops if o.get("operationId"))
        raw_max += p.read_text(encoding="utf-8").count("maxLength:")
    assert summary["openapi_schemas"] == raw_schemas
    assert summary["operations"] == raw_ops and summary["operations_with_operation_id"] == raw_ids
    assert summary["properties_with_max_length"] > 0 and raw_max > 0
    assert "properties" in events["envelope"]
    assert not any("envelope" in e.get("properties", {}) for e in events["events"].values())
    assert summary["openapi_extensions"] == sum(
        len(v) for p in dm.OPENAPI.glob("*.yaml") for v in dm.collect_extensions(yaml.safe_load(p.read_text())).values()
    )


def test_events_have_publisher_and_subscribers() -> None:
    events = yaml.safe_load(dm.build()["events.yaml"])["events"]
    assert events and all(e["publisher"] == e["source"].removeprefix("rt://") for e in events.values())
    assert all(e["publisher"] not in e["subscribers"] for e in events.values())
    assert any(e["subscribers"] for e in events.values())


def test_summary_sections() -> None:
    s = json.loads(dm.build()["interfaces.summary.json"])
    assert set(dm.CONCEPT_PATTERNS) == set(s["concepts"])
    assert all(c["names"] == sorted(c["names"]) and c["pattern"] for c in s["concepts"].values())
    assert set(s["openapi_versions"]) == {p.stem for p in dm.OPENAPI.glob("*.yaml")}
    assert set(s["forms"]) == {"money", "person_ref", "product_ref", "error", "pagination"}
    assert set(s["enum_case"]) == {"values_not_lower_case"}
    full = dm.summary()
    assert {"enums_by_family", "values_by_family"} <= set(full["enum_case"])
    assert s == dm.committed_summary(full)


def _numbers(node: object) -> list[object]:
    if isinstance(node, dict):
        return [n for v in node.values() for n in _numbers(v)]
    if isinstance(node, list):
        return [n for v in node for n in _numbers(v)]
    return [node] if isinstance(node, (int, float)) else []


def test_no_volatile_totals_in_git() -> None:
    """GEN-REGISTRY-1: счётчик в закоммиченном файле — конфликт (или тихое устаревание) у параллельных PR."""
    files = dm.build()
    assert _numbers(json.loads(files["interfaces.summary.json"])) == []
    for name, content in files.items():
        if name.startswith("interfaces.") and name.endswith(".yaml"):
            doc = yaml.safe_load(content)
            assert "operations" not in doc, name
            sides = [line for line in content.splitlines() if line.startswith(("      request:", "      response:"))]
            assert sides and all(line.endswith((":", " []")) for line in sides), f"{name}: used_by в одну строку"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
    )


def _spec(properties: list[str], operations: list[str]) -> str:
    ref = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Thing"}}}}
    return yaml.safe_dump(
        {
            "openapi": "3.1.0",
            "paths": {f"/{op}": {"get": {"operationId": op, "responses": {"200": ref}}} for op in operations},
            "components": {
                "schemas": {"Thing": {"type": "object", "properties": {p: {"type": "string"} for p in properties}}}
            },
        },
        sort_keys=False,  # порядок свойств как в контракте
    )


@pytest.mark.parametrize("second", ["b", "a"], ids=["different-contracts", "same-contract"])
def test_parallel_branches_merge_cleanly(tmp_path, monkeypatch, second) -> None:  # noqa: ANN001
    """Две ветки добавляют по свойству и операции — реестр сливается без конфликта и совпадает с выгрузкой."""
    repo, specs, out = tmp_path, tmp_path / "openapi", tmp_path / "as-is"
    specs.mkdir()
    monkeypatch.setattr(dm, "OPENAPI", specs)
    monkeypatch.setattr(dm, "OUT", out)
    base_ops = ["get_a", "get_m", "get_z"]
    for stem in ("a", "b"):
        (specs / f"{stem}.yaml").write_text(_spec(["id", "name", "title"], [f"{stem}_{o}" for o in base_ops]))

    def change(stem: str, prop: str, op: str) -> None:
        doc = yaml.safe_load((specs / f"{stem}.yaml").read_text())
        ops = [o[1:] for o in doc["paths"]]
        props = list(doc["components"]["schemas"]["Thing"]["properties"])
        props.insert(props.index("name") if prop.startswith("client") else len(props), prop)
        (specs / f"{stem}.yaml").write_text(_spec(props, sorted([*ops, f"{stem}_{op}"])))

    def commit(message: str) -> None:
        assert dm.main([]) == 0
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", message)

    _git(repo, "init", "-q", "-b", "main")
    commit("base")
    _git(repo, "checkout", "-qb", "one")
    change("a", "client_id", "get_b")
    commit("one")
    _git(repo, "checkout", "-qb", "two", "main")
    change(second, "amount", "get_y")
    commit("two")
    _git(repo, "merge", "-q", "--no-edit", "one")  # конфликт — CalledProcessError
    assert dm.main(["--check"]) == 0, "слитый реестр разошёлся с выгрузкой"


def test_report_prints_counts_without_writing(tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    monkeypatch.setattr(dm, "OUT", tmp_path)
    assert dm.main(["--report"]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["operations"] > 0
    assert not list(tmp_path.iterdir())


def test_enum_family() -> None:
    assert [dm._enum_family(v) for v in ("new", "in_progress", "NEW", "IN_PROGRESS", "in-progress", "inProgress")] == [
        "lower", "lower", "UPPER", "UPPER", "kebab", "camel"
    ]  # fmt: skip


def test_deterministic_and_clean() -> None:
    first, second = dm.build(), dm.build()
    assert first == second
    assert set(first) == {f"interfaces.{p.stem}.yaml" for p in dm.OPENAPI.glob("*.yaml")} | {
        "events.yaml",
        "interfaces.summary.json",
    }
    blob = "".join(first.values())
    assert "/home/" not in blob and "worktrees" not in blob
    for name, content in first.items():
        if name.endswith(".json"):
            assert json.dumps(json.loads(content), ensure_ascii=False, sort_keys=True, indent=2) + "\n" == content
        else:
            yaml.safe_load(content)  # flow-YAML валиден


def test_write_mode_keeps_foreign_files(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    foreign = tmp_path / "erp.tables.yaml"
    foreign_json = tmp_path / "summary.json"
    foreign.write_text("tables: []\n")
    foreign_json.write_text("{}\n")
    (tmp_path / "interfaces.gone.yaml").write_text("old\n")
    monkeypatch.setattr(dm, "OUT", tmp_path)
    assert dm.main([]) == 0
    assert foreign.read_text() == "tables: []\n" and foreign_json.read_text() == "{}\n"
    assert not (tmp_path / "interfaces.gone.yaml").exists()
    assert dm.main(["--check"]) == 0  # чужие файлы сверку не ломают


def test_check_detects_stale_register(tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    monkeypatch.setattr(dm, "OUT", tmp_path)
    assert dm.main([]) == 0
    (tmp_path / "interfaces.summary.json").write_text("{}\n")
    assert dm.main(["--check"]) == 1
    assert "make data-model-as-is-interfaces" in capsys.readouterr().err


def test_committed_register_is_fresh() -> None:
    assert dm.main(["--check"]) == 0, "реестр интерфейсов устарел — выполните make data-model-as-is-interfaces"
