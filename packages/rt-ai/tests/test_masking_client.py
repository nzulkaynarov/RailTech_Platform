"""Маска клиента: общие векторы с CRM, возврат значений и политики (бывший `apps/eds/tests/test_pii.py`, ADR-0035)."""

import json
from pathlib import Path
from typing import Any

import pytest

from rt_ai.masking import TokenMap, mask_for_model_reversible, restore

VECTORS = json.loads(
    Path(__file__).resolve().parents[2].joinpath("contracts/pii/policy-vectors.json").read_text(encoding="utf-8")
)["vectors"]

BUSINESS_KEPT = [
    "ИНН 305123456",
    "р/с 20208000900123456001, МФО 00014",
    "Телефон +998 90 123-45-67 и 901234567",
    "почта ivan.petrov@mail.uz",
    "акт от 31.10.2026 на сумму 150 000 сум",
    "исх. № 04-12/3456 от 28.10.2026",
    "номер 4111 1111 1111 1112",
    "счёт 2020 8000 9001 2345 6001",
]


@pytest.mark.parametrize("vector", VECTORS, ids=[v["text"][:50] for v in VECTORS])
def test_shared_vectors_with_crm(vector: dict[str, Any]) -> None:
    text = str(vector["text"])
    business = mask_for_model_reversible(text, "business", TokenMap())
    strict = mask_for_model_reversible(text, "strict", TokenMap())
    for hidden in vector["business_hidden"]:
        assert hidden not in business, (hidden, business)
    for kept in vector["business_kept"]:
        assert kept in business, (kept, business)
    for hidden in vector["strict_hidden"]:
        assert hidden not in strict, (hidden, strict)


@pytest.mark.parametrize("raw", BUSINESS_KEPT)
def test_business_keeps_company_requisites(raw: str) -> None:
    tokens = TokenMap()
    assert mask_for_model_reversible(raw, "business", tokens) == raw
    assert not tokens


@pytest.mark.parametrize("policy", ["business", "strict"])
def test_passport_like_reference_number_is_hidden_but_comes_back_locally(policy: str) -> None:
    """Исходящий номер, похожий на паспорт («KC1234567»), не теряется: модель видит токен, значение возвращается."""
    tokens = TokenMap()
    masked = mask_for_model_reversible("Исх. № KC1234567 от 28.10.2026", policy, tokens)  # type: ignore[arg-type]
    assert "KC1234567" not in masked
    token = masked.split("№ ")[1].split(" ")[0]
    assert restore(token, tokens) == "KC1234567"
    assert restore("[passport-9]", tokens) == "[passport-9]"  # чужой токен остаётся как есть
