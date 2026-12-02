"""ЕД-6: «запись выбирают, а не вписывают» — тела запросов Платформы и Кабинета (scripts/records_not_text.py)."""

from __future__ import annotations

from typing import Any

from records_not_text import PATTERNS, load_allowlist, scan, scan_spec

# Хвост ЕД-6 по контрактам: число записей в records-not-text-allowlist.json. Только вниз.
BASELINE = 37


def spec_with(prop: str, schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "paths": {
            "/x": {
                "post": {
                    "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/XIn"}}}}
                }
            }
        },
        "components": {"schemas": {"XIn": {"type": "object", "properties": {prop: schema}}}},
    }


def keys(spec: dict[str, Any]) -> list[str]:
    return [v.key for v in scan_spec("t.yaml", spec)]


def test_typed_record_fields_are_found() -> None:
    for prop in (
        "signatory_name",
        "contact_person",
        "counterparty_person",
        "to_email",
        "outgoing_number",
        "unit",
        "currency",
        "person",
        "to_name",
    ):
        assert keys(spec_with(prop, {"type": "string"})) == [f"t.yaml: XIn.{prop}"], prop
    assert keys(spec_with("unit", {"type": ["string", "null"]})) == ["t.yaml: XIn.unit"]


def test_a_record_a_choice_or_a_mark_is_not_a_violation() -> None:
    assert keys(spec_with("person", {"type": "string", "format": "uuid"})) == []
    assert keys(spec_with("currency", {"type": "string", "enum": ["UZS", "USD"]})) == []
    assert keys(spec_with("person_id", {"type": "string"})) == []
    assert keys(spec_with("unit", {"type": "string", "x-free-text": "клиент пишет своими словами"})) == []
    assert keys(spec_with("signatory_name", {"type": "string", "x-record-snapshot-of": "signer_id"})) == []
    assert keys(spec_with("unit", {"type": "integer"})) == []


def test_only_request_bodies_are_read() -> None:
    spec = spec_with("unit", {"type": "string"})
    spec["paths"]["/x"] = {"get": spec["paths"]["/x"]["post"]}
    assert keys(spec) == []


def test_nested_and_inline_bodies_are_read() -> None:
    spec = spec_with("unit", {"type": "string"})
    spec["components"]["schemas"]["Outer"] = {
        "type": "object",
        "properties": {"lines": {"type": "array", "items": {"$ref": "#/components/schemas/XIn"}}},
    }
    spec["paths"]["/y"] = {
        "put": {"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Outer"}}}}}
    }
    spec["paths"]["/z"] = {
        "post": {
            "requestBody": {
                "content": {
                    "application/json": {"schema": {"type": "object", "properties": {"currency": {"type": "string"}}}}
                }
            }
        }
    }
    assert sorted(keys(spec)) == ["t.yaml: XIn.unit", "t.yaml: post /z.currency"]


def test_every_pattern_has_words_for_the_developer() -> None:
    for pattern in PATTERNS:
        assert len(pattern.use) > 20


def test_current_violations_are_exactly_the_allowlist() -> None:
    allowed = {f"{e['file']}: {e['schema']}.{e['property']}" for e in load_allowlist()}
    found = {v.key: v for v in scan()}
    new = [str(v) for k, v in found.items() if k not in allowed]
    assert not new, (
        "новое поле вписывается текстом, а это запись; выберите её (id) или пометьте x-free-text:\n" + "\n".join(new)
    )
    stale = sorted(allowed - found.keys())
    assert not stale, f"исправлено — уберите из records-not-text-allowlist.json и уменьшите BASELINE: {stale}"
    assert all(len(e["reason"]) > 20 for e in load_allowlist())


def test_the_backlog_only_goes_down() -> None:
    assert len(load_allowlist()) == BASELINE
