"""Подставные ответы шлюза стенда (`packages/contracts/ai/stub-answers.json`) против схем и разбора ERP.

Стенд приёмки ходит через шлюз с подставной моделью (ADR-0035 п. 4г); если ответ не по схеме функции или разбор его
отбрасывает, заявка и письмо на приёмке выглядят пустыми. Здесь каждый ответ проверяется схемой функции и тем же
разбором, что и ответ настоящей модели.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import jsonschema
import pytest

from ai.services import compose, intake, letter, price_list

RELATIVE = Path("packages") / "contracts" / "ai" / "stub-answers.json"
# В контейнере тестов ERP контракты смонтированы в /packages/contracts, на хосте — в корне репозитория.
FILE = next(
    (
        base / RELATIVE
        for base in (Path("/"), *Path(__file__).resolve().parents)
        if (base / RELATIVE).exists()
    ),
    None,
)

pytestmark = pytest.mark.skipif(
    FILE is None, reason="packages/contracts не смонтирован"
)


def answers() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8"))


def test_every_stub_answer_matches_its_function_schema() -> None:
    schemas = {
        "intake": intake.RESULT_SCHEMA,
        "compose": compose.COMPOSE_RESULT_SCHEMA,
        "price_list": price_list.PRICE_RESULT_SCHEMA,
        "letter_header": letter.SCHEMA,
    }
    data = answers()
    assert set(data) - {"$comment"} == set(schemas)
    for function, schema in schemas.items():
        jsonschema.validate(data[function], schema)


def test_request_and_price_answers_survive_the_parsers() -> None:
    data = answers()
    for function in ("intake", "compose"):
        rows = intake.normalize_items(data[function]["items"], {"H87", "MTR"})
        assert len(rows) == len(data[function]["items"])
        assert all(row["name"] and row["quantity"] >= 1 for row in rows)
    prices = price_list._normalize_ai_rows(data["price_list"]["rows"])
    assert len(prices) == len(data["price_list"]["rows"])
    assert all(row["Наименование"] and row["Цена"] for row in prices)


def test_letter_answer_gives_header_fields_without_loss() -> None:
    fields = letter.clean_fields(answers()["letter_header"], date(2026, 12, 3))
    for key in (
        "sender_name",
        "sender_ref_number",
        "sender_ref_date",
        "subject",
        "summary",
        "contact_name",
        "contact_phone",
        "country",
    ):
        assert fields[key], key
    assert fields["kind"] == "request"
