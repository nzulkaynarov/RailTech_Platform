"""КОЛОКОЛ-3: что BFF отдаёт Платформе по строкам, которые ERP закрывает, когда сделано.

Строки — в том виде, как их отдаёт список уведомлений ERP (поля, заголовки, параметры из кода ERP).
Результат `map_erp`/`map_crm` лежит в `apps/platform/web/e2e/fixtures/bell3-bff-rows.json`: на нём
построен e2e `bell3-done-leaves`, снимки — реальный путь ERP -> BFF, а не вымышленные вкладки.
Фикстура разошлась с кодом — `REGEN_BELL3_ROWS=1 pytest tests/test_bell3_rows.py`.
"""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from app.feeds.notifications import map_crm, map_erp, tab_of

FIXTURE = Path(__file__).resolve().parents[2] / "web" / "e2e" / "fixtures" / "bell3-bff-rows.json"
CREATED = "2026-11-30T07:55:00Z"
DEALS = {
    12: {
        "id": 12,
        "number": "PRJ-2026-007",
        "company_name": "ООО Пример Логистик",
        "stage_code": "CALCULATING",
        "title": "Насосные агрегаты",
    }
}


def _erp(
    i: int, code: str, title: str, message: str, params: dict[str, Any], deal: int | None
) -> dict[str, Any]:
    return {
        "id": i,
        "event_code": code,
        "event_params": params,
        "title": title,
        "message": message,
        "link": "",
        "deal": deal,
        "is_read": False,
        "created_at": CREATED,
    }


# (кто, имя снимка, ключ закрытия, источник, строка)
CASES: list[tuple[str, str, str, str, dict[str, Any]]] = [
    (
        "accountant@demo.example",
        "bell-draft-invoice",
        "PRJ-2026-007",
        "erp",
        _erp(
            101,
            "invoice.draft_created",
            "Счёт создан черновиком",
            "По сделке PRJ-2026-007 создан счёт СЧ-2026/041 — проверьте и выставьте",
            {"deal_id": 12, "number": "СЧ-2026/041"},
            12,
        ),
    ),
    (
        "engineer@demo.example",
        "bell-calc-task",
        "PRJ-2026-007",
        "erp",
        _erp(
            102,
            "deal.calc_assigned",
            "Задание на расчёт",
            "Расчёт по заявке PRJ-2026-007 до 30.11.2026.",
            {"deal_id": 12, "due": "2026-11-30", "calc_open": True},
            12,
        ),
    ),
    (
        "supply@demo.example",
        "bell-partner-shipped",
        "ЗП-2026/012",
        "erp",
        _erp(
            103,
            "supplier_order.partner_shipped",
            "Партнёр отгрузил заказ ЗП-2026/012",
            "«ООО Партнёр»: накладная 55.",
            {"number": "ЗП-2026/012", "supplier": "ООО Партнёр", "supplier_doc": "55"},
            None,
        ),
    ),
    (
        "manager@demo.example",
        "bell-dispute",
        "PRJ-2026-007",
        "erp",
        _erp(
            104,
            "delivery.line_disputed",
            "Клиент оспорил поставку",
            "Сделка PRJ-2026-007, строка 1 «Контактор»: не тот артикул",
            {"deal_id": 12, "line_no": 1},
            12,
        ),
    ),
    (
        "director@demo.example",
        "bell-signed-notice",
        "",
        "erp",
        _erp(
            105, "", "Подписан: договор CT-2026/001", "Подписал Юрист. Код проверки AB12.", {}, None
        ),
    ),
    (
        "lawyer@demo.example",
        "bell-visa",
        "CT-2026/002",
        "crm",
        {
            "id": 106,
            "tab": "decisions",
            "title": "Нужна виза: Договор CT-2026/002",
            "subtitle": "Шаг юриста",
            "object_kind": "approval",
            "object_id": "0b1f5c0e-9a51-4c43-8a0e-3c1f0a2d5e01",
            "object_number": "CT-2026/002",
            "kind": "visa_commercial",
            "read": False,
            "created_at": CREATED,
        },
    ),
]


def _mapped() -> list[dict[str, Any]]:
    out = []
    for who, shot, number, source, row in CASES:
        item = map_erp(row, DEALS) if source == "erp" else map_crm(row)
        assert item is not None
        body = item.model_dump(mode="json", exclude_none=True)
        body.pop("id")
        body.pop("created_at")
        out.append({"who": who, "shot": shot, "number": number, "item": body})
    return out


def test_fixture_is_what_the_bff_returns() -> None:
    rows = _mapped()
    if os.environ.get("REGEN_BELL3_ROWS"):
        FIXTURE.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == rows


@pytest.mark.parametrize(
    "code",
    [
        "deal.calc_assigned",
        "deal.calc_executor_missing",
        "invoice.draft_created",
        "supplier_order.partner_shipped",
    ],
)
def test_actions_that_erp_closes_when_done_are_in_the_action_list(code: str) -> None:
    assert tab_of(code) == "decisions"


def test_signed_notice_is_a_message_not_an_action() -> None:
    item = map_erp(CASES[4][4], DEALS)
    assert item is not None
    assert (item.tab, item.needs_action) == ("system", False)


@pytest.mark.parametrize("known", [True, False])
def test_a_missing_executor_row_keeps_the_request_and_the_names(known: bool) -> None:
    message = (
        "Ещё заявок: 4 (в переданных). PRJ-2026-007: нет исполнителя: услуги. "
        "Взять могут: Инженер Первый, Инженер Второй."
    )
    row = _erp(110, "deal.calc_executor_missing", "Расчёту нужен исполнитель", message, {}, 12)
    item = map_erp(row, DEALS if known else {})
    assert item is not None
    # The text is the whole subtitle: nothing is put before it and nothing is cut off
    assert item.subtitle == message


def test_a_missing_executor_row_without_the_number_gets_the_deal_line() -> None:
    message = "Услуги — взять могут: Инженер Первый."
    row = _erp(111, "deal.calc_executor_missing", "Расчёту нужен исполнитель", message, {}, 12)
    item = map_erp(row, DEALS)
    assert item is not None
    assert item.subtitle == f"PRJ-2026-007 · {message}"


HANDED = "Заявок и проектов: 3. Передал(а) Менеджер Первый."
DEAL_LINE = "PRJ-2026-007 · ООО Пример Логистик"


@pytest.mark.parametrize(
    ("count", "language", "subtitle"),
    [
        (3, "ru", HANDED),
        (1, "ru", DEAL_LINE),
        (None, "ru", DEAL_LINE),
        (3, "uz", DEAL_LINE),
        (3, "en", DEAL_LINE),
    ],
)
def test_a_hand_over_row_names_one_request_or_counts_several(
    count: int | None, language: str, subtitle: str
) -> None:
    params = {} if count is None else {"count": count}
    row = _erp(112, "calc.request_handed_over", "Вам передали заявки", HANDED, params, 12)
    item = map_erp(row, DEALS, language)
    assert item is not None
    assert item.subtitle == subtitle
