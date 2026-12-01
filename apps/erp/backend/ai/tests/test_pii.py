"""Маска ПД перед моделью (ADR-0034 §8): те же правила и те же общие векторы, что у CRM и EDS."""

import json
from pathlib import Path

import pytest
from ai.services.pii import allows_scans, mask_for_model

_VECTORS_FILE = Path(__file__).resolve()
for _parent in _VECTORS_FILE.parents:
    candidate = _parent / "packages/contracts/pii/policy-vectors.json"
    if candidate.exists():
        VECTORS = json.loads(candidate.read_text(encoding="utf-8"))["vectors"]
        break
else:  # pragma: no cover — образ тестов без каталога контрактов
    VECTORS = []


@pytest.mark.skipif(not VECTORS, reason="общие векторы маски недоступны в этом окружении")
@pytest.mark.parametrize("vector", VECTORS, ids=[v["text"][:50] for v in VECTORS])
def test_shared_vectors(vector):
    text = vector["text"]
    business, strict = mask_for_model(text, "business"), mask_for_model(text, "strict")
    for hidden in vector["business_hidden"]:
        assert hidden not in business, (hidden, business)
    for kept in vector["business_kept"]:
        assert kept in business, (kept, business)
    for hidden in vector["strict_hidden"]:
        assert hidden not in strict, (hidden, strict)


def test_business_keeps_company_requisites_and_strict_hides_them():
    text = "Поставщик ООО «Демо», ИНН 301234567, тел. +998 90 123 45 67, info@demo.test"
    assert mask_for_model(text, "business") == text
    strict = mask_for_model(text, "strict")
    assert "301234567" not in strict and "123 45 67" not in strict and "info@demo.test" not in strict


def test_scans_go_to_the_model_only_under_business():
    assert allows_scans("business") and not allows_scans("strict")
