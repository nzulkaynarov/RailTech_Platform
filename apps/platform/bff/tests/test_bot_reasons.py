"""The queue says why the bot passed the lead on in words, never as a code."""

import json
from pathlib import Path

import pytest

from app.feeds.bot_reasons import BOT_REASONS, bot_reason

_I18N = Path(__file__).resolve().parents[2] / "web" / "src" / "shared" / "i18n"


@pytest.mark.parametrize(("index", "language"), [(0, "ru"), (1, "uz"), (2, "en")])
def test_same_texts_as_the_spa_dictionary(index: int, language: str) -> None:
    spa = json.loads((_I18N / language / "dictionary.json").read_text(encoding="utf-8"))
    assert spa["bot"]["reason"] == {code: texts[index] for code, texts in BOT_REASONS.items()}


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("dialog: document_not_found", "нужного документа нет"),
        ("dialog: smalltalk", None),
        ("dialog: kb", None),
        ("dialog: document_match", None),
        ("dialog: best_score=0.31 < 0.6", "в базе знаний нет уверенного ответа"),
        ("dialog: something_new", "другая причина"),
        ("Нужен расчёт к пятнице", "Нужен расчёт к пятнице"),
        (None, None),
    ],
)
def test_note_in_words(note: str | None, expected: str | None) -> None:
    assert bot_reason(note) == expected
