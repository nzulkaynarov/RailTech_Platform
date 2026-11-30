import json
from pathlib import Path

import pytest

from app.domain.client_requests import PLATFORM_STATUS_RU, platform_status_label
from app.domain.stages import Stage, lead_number

DICTIONARY = Path(__file__).parents[4] / "platform/web/src/shared/i18n/ru/dictionary.json"


def test_every_stage_has_platform_label() -> None:
    for stage in Stage:
        assert platform_status_label(stage.value)


def test_closed_stages_use_platform_words() -> None:
    assert platform_status_label("lost") == "Отказ"
    assert platform_status_label("unresponsive") == "Без ответа"
    assert platform_status_label("won") == "Клиент"
    assert platform_status_label("customer") == "Клиент"


def test_labels_match_platform_dictionary() -> None:
    if not DICTIONARY.exists():
        pytest.skip("platform web sources are not in this checkout")
    words = json.loads(DICTIONARY.read_text(encoding="utf-8"))["status"]["lead"]
    assert {k.value: v for k, v in PLATFORM_STATUS_RU.items()} == words


def test_lead_number_is_padded() -> None:
    assert lead_number(42) == "L-0042"
