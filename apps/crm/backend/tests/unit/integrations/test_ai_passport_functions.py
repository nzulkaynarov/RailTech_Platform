"""Функции ИИ CRM в схеме паспорта вызова (ADR-0035) = метки `feature`, которые CRM шлёт шлюзу."""

import json
from pathlib import Path

from app.integrations.llm_usage import FEATURE_BY_PURPOSE

ROOT = Path(__file__).resolve().parents[6]
SCHEMA = ROOT / "packages" / "contracts" / "ai" / "call-passport.schema.json"


def test_crm_function_list_matches_the_features_crm_sends() -> None:
    branches = json.loads(SCHEMA.read_text(encoding="utf-8"))["allOf"]
    crm = next(b for b in branches if b["if"]["properties"]["system"]["const"] == "crm")
    assert set(crm["then"]["properties"]["function"]["enum"]) == set(FEATURE_BY_PURPOSE.values())
