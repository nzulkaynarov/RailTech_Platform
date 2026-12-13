"""Перенос текста причины отказа в код (миграция c2916dfdbdac): подписи и правило совпадения."""

import importlib.util
from pathlib import Path

import pytest

PATH = (
    Path(__file__).parents[2] / "alembic" / "versions" / "20261212_0914_deals_lost_reason_code.py"
)
spec = importlib.util.spec_from_file_location("lost_reason_code_revision", PATH)
assert spec is not None
assert spec.loader is not None
revision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(revision)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Дорого", "PRICE"),
        ("  дорого  ", "PRICE"),
        ("ВЫБРАЛИ КОНКУРЕНТА", "COMPETITOR"),
        ("Нет бюджета", "NO_BUDGET"),
        ("Byudjet yöq", "NO_BUDGET"),  # новая азбука
        ("Byudjet yoq", "NO_BUDGET"),  # написание, которое могло быть сохранено раньше
        ("Не актуально", "NOT_RELEVANT"),
        ("Не вышли на связь", "NO_CONTACT"),
        ("Другое", "OTHER"),  # прежняя строка настройки CRM — значение OTHER справочника ERP
        ("Другое — комментарий", "OTHER"),
        ("Клиент передумал", "CHANGED_MIND"),
        ("Mijoz javob bermayapti", "NO_REPLY"),
        ("Too expensive", "PRICE"),
        # не совпало ничего: остаётся текстом, код не выдумывается
        ("Выбрал другого поставщика", None),
        ("Дорого, но не только", None),
        ("", None),
        (None, None),
    ],
)
def test_code_for_matches_only_equal_labels(text: str | None, code: str | None) -> None:
    assert revision.code_for(text) == code


def test_every_former_crm_reason_is_mapped() -> None:
    former = [
        "Дорого",
        "Выбрали конкурента",
        "Нет бюджета",
        "Не актуально",
        "Не вышли на связь",
        "Другое",
    ]
    assert [revision.code_for(r) for r in former] == [
        "PRICE",
        "COMPETITOR",
        "NO_BUDGET",
        "NOT_RELEVANT",
        "NO_CONTACT",
        "OTHER",
    ]


def test_initial_copy_has_the_six_lead_values_in_the_shape_the_service_reads() -> None:
    from app.domain.close_reasons import lead_choices
    from app.integrations.erp_dictionaries import parse_close_reason

    parsed = [parse_close_reason(item) for item in revision.initial_copy()["items"]]
    reasons = [r for r in parsed if r is not None]
    assert [r.code for r in lead_choices(reasons)] == [
        "PRICE",
        "COMPETITOR",
        "NO_BUDGET",
        "NOT_RELEVANT",
        "NO_CONTACT",
        "OTHER",  # «Другое» в окне лида — последним
    ]
    assert all(r.name_ru and r.name_uz and r.name_en for r in reasons)
    assert next(r for r in reasons if r.code == "OTHER").requires_comment
