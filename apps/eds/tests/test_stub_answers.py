"""Подставные ответы шлюза стенда (`packages/contracts/ai/stub-answers.json`) против схем и разбора помощника EDS.

Стенд приёмки ходит через шлюз с подставной моделью (ADR-0035 п. 4г); если ответ не по схеме функции или разбор его
отбрасывает, помощник («Заполнить из файла», «Подготовить текст», «Перевести») на приёмке выглядит пустым. Каждый ответ
проверяется схемой функции и тем же разбором, что и ответ настоящей модели.
"""

import json
from datetime import date
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from rt_docs import markdown_to_body, validate_body

from app.ai import gateway
from app.services import letter_assist, letter_intake

FILE = next(
    (
        base / "packages" / "contracts" / "ai" / "stub-answers.json"
        for base in Path(__file__).resolve().parents
        if (base / "packages" / "contracts" / "ai" / "stub-answers.json").exists()
    ),
    None,
)

pytestmark = pytest.mark.skipif(FILE is None, reason="packages/contracts не найден")


def answers() -> dict[str, Any]:
    assert FILE is not None
    data: dict[str, Any] = json.loads(FILE.read_text(encoding="utf-8"))
    return data


def test_every_eds_stub_answer_matches_its_function_schema() -> None:
    data = answers()
    schemas = {
        "letter_intake": letter_intake.SCHEMA,
        "letter_draft": letter_assist.SCHEMA,
        "letter_translate": letter_assist.SCHEMA,
    }
    assert set(gateway.FUNCTION_ALIASES) == set(schemas)  # новая функция EDS без схемы здесь — красный тест
    assert set(schemas) <= set(data)
    for function, schema in schemas.items():
        jsonschema.validate(data[function], schema)


def test_intake_answer_survives_the_parser() -> None:
    fields = letter_intake.clean(
        answers()["letter_intake"],
        masked=None,
        kinds={"bank", "supplier", "government", "other"},
        raw="",
        today=date(2026, 12, 3),
    )
    assert fields.sender_name
    assert fields.sender_ref_number
    assert fields.sender_ref_date == date(2026, 11, 28)
    assert fields.subject
    assert fields.summary
    assert fields.kind == "supplier"


@pytest.mark.parametrize("function", ["letter_draft", "letter_translate"])
def test_draft_and_translation_answers_become_valid_bodies(function: str) -> None:
    answer = answers()[function]
    imported = markdown_to_body(answer["markdown"], lang="ru")
    validate_body(imported.body)
    assert imported.body["doc"]["content"]
    assert (answer["back_translation"] is not None) == (function == "letter_translate")
