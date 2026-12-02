"""Слова стадий сделки в заметках о смене стадии: коды шины в историю лида не попадают."""

import json
from pathlib import Path
from typing import cast

import pytest

from app.services.erp_event_handlers import _DEAL_STAGE_WORDS, _word


def _contract_stages() -> list[str]:
    root = Path(__file__).resolve().parents[5]
    defs = json.loads((root / "packages/contracts/events/erp/_defs.v1.json").read_text())
    return cast("list[str]", defs["$defs"]["DealStage"]["enum"])


def test_every_contract_stage_has_a_word() -> None:
    stages = _contract_stages()
    assert "quote_sent" in stages
    assert [s for s in stages if s not in _DEAL_STAGE_WORDS] == []


@pytest.mark.parametrize(
    ("code", "word"), [("quoting", "расчёт КП"), ("quote_sent", "КП клиенту"), ("warp", "другое")]
)
def test_stage_word_and_neutral_word_for_unknown_code(code: str, word: str) -> None:
    assert _word(_DEAL_STAGE_WORDS, code) == word
