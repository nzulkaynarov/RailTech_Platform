"""As-is реестр модели данных (MODEL-ASIS-2): единый nullable, $ref только именем, составы как есть, детерминизм."""

from __future__ import annotations

import json

import data_model_as_is as dm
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


def test_counts_match_sources() -> None:
    files = dm.build()
    summary = json.loads(files["summary.json"])["counts"]
    events = json.loads(files["events.json"])
    assert summary["event_types"] == len(event_types()) == len(events["events"])
    raw = 0
    for p in sorted(dm.OPENAPI.glob("*.yaml")):
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        raw += len((doc.get("components") or {}).get("schemas") or {})
    assert summary["openapi_schemas"] == raw
    assert "envelope" in events and "properties" in events["envelope"]
    assert not any("envelope" in e["data"].get("properties", {}) for e in events["events"].values())


def test_deterministic_and_clean() -> None:
    first, second = dm.build(), dm.build()
    assert first == second
    blob = "".join(first.values())
    assert "/home/" not in blob and "worktrees" not in blob
    for name, content in first.items():
        assert json.dumps(json.loads(content), ensure_ascii=False, sort_keys=True, indent=2) + "\n" == content, name


def test_committed_register_is_fresh() -> None:
    assert dm.main(["--check"]) == 0, "выполните make -C packages/contracts generate и закоммитьте data-model/as-is"
