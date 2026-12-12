"""Причины закрытия: выбор причины отказа лида из справочника ERP (DM-CLOSE-REASONS-1)."""

import pytest

from app.domain.close_reasons import (
    OTHER_REASON,
    CloseReason,
    LostReason,
    find_by_code,
    lead_choices,
    pick_lead_reason,
)


def reason(code: str, ru: str, uz: str = "", en: str = "", **kw: object) -> CloseReason:
    return CloseReason(code=code, name_ru=ru, name_uz=uz, name_en=en, **kw)  # type: ignore[arg-type]


LEAD = {"applies_to_lead": True}
REASONS = [
    reason("NO_BUDGET", "Нет бюджета", "Byudjet yöq", "No budget", sort_order=130, **LEAD),
    reason("PRICE", "Дорого", "Qimmat", "Too expensive", sort_order=110, **LEAD),
    reason("OTHER", "Другое — комментарий", "Boşqa — izoh", "Other — comment", **LEAD),
    reason("OLD", "Выключена", "", "", is_active=False, **LEAD),
    reason("ERROR", "Оформлена по ошибке", "", "", applies_to_request=True),  # только заявка
]


def test_choices_are_active_lead_values_in_display_order() -> None:
    assert [r.code for r in lead_choices(REASONS)] == ["OTHER", "PRICE", "NO_BUDGET"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("PRICE", LostReason("PRICE", "Дорого")),
        (" price ", LostReason("PRICE", "Дорого")),
        # подпись прежней версии клиента: на любом из трёх языков, без учёта регистра и пробелов
        ("  дорого ", LostReason("PRICE", "Дорого")),
        ("Qimmat", LostReason("PRICE", "Дорого")),
        ("no budget", LostReason("NO_BUDGET", "Нет бюджета")),
        # неизвестное, пустое, выключенное и «только для заявки» — «Другое» из справочника
        ("не знаю", LostReason("OTHER", "Другое — комментарий")),
        (None, LostReason("OTHER", "Другое — комментарий")),
        ("", LostReason("OTHER", "Другое — комментарий")),
        ("OLD", LostReason("OTHER", "Другое — комментарий")),
        ("ERROR", LostReason("OTHER", "Другое — комментарий")),
    ],
)
def test_pick_lead_reason(value: str | None, expected: LostReason) -> None:
    assert pick_lead_reason(value, REASONS) == expected


def test_without_a_dictionary_the_reason_is_still_code_other() -> None:
    assert pick_lead_reason("Дорого", []) == LostReason(code="OTHER", text=OTHER_REASON)
    assert pick_lead_reason(None, []) == LostReason(code="OTHER", text=OTHER_REASON)


def test_other_label_comes_from_the_list_even_when_the_value_is_switched_off() -> None:
    off = CloseReason(
        code="OTHER", name_ru="Другое — комментарий", name_uz="", name_en="", is_active=False
    )
    assert pick_lead_reason(None, [off]) == LostReason(code="OTHER", text="Другое — комментарий")
    assert pick_lead_reason("PRICE", [off]) == LostReason(code="OTHER", text="Другое — комментарий")


def test_find_by_code_ignores_case_and_activity() -> None:
    assert find_by_code("old", REASONS) is REASONS[3]
    assert find_by_code("", REASONS) is None
    assert find_by_code("NOPE", REASONS) is None
