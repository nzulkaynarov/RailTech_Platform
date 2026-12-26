"""The team channel card says why the bot passed the lead on in words, never as a code."""

import json
import re
from pathlib import Path

import pytest

from app.services import channel_texts as tx
from app.services.channel_card import why

_APP = Path(__file__).resolve().parents[3] / "app"
_SPA = Path(__file__).resolve().parents[5] / "platform/web/src/shared/i18n/ru/dictionary.json"


def test_same_texts_as_the_platform_dictionary() -> None:
    assert json.loads(_SPA.read_text(encoding="utf-8"))["bot"]["reason"] == tx.BOT_REASONS


def test_every_policy_reason_has_a_text() -> None:
    policy = (_APP / "domain/dialog_policy.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'reason="([a-z_]+)"', policy))
    codes |= set(re.findall(r'"(human_requested|stop_word|smalltalk|kb)"', policy))
    assert codes <= set(tx.BOT_REASONS)


@pytest.mark.parametrize(
    ("codes", "note", "expected"),
    [
        (["kb_gap_streak"], "dialog: best_score=0.3 < 0.6", "в базе знаний нет уверенного ответа"),
        (["kb_gap_streak"], "dialog: brand_new_code", "другая причина"),
        ([], "Нужен расчёт к пятнице", "Нужен расчёт к пятнице"),
    ],
)
def test_note_in_words(codes: list[str], note: str, expected: str) -> None:
    line = why(codes, note)
    assert line.endswith(expected)
    assert "dialog:" not in line


def test_a_reason_already_named_is_not_repeated() -> None:
    assert why(["human_requested"], "dialog: human_requested") == "Просит человека"
