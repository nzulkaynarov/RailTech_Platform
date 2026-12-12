"""Настройка `deals` после переезда причин отказа в ERP (DM-CLOSE-REASONS-1)."""

import pytest
from pydantic import ValidationError

from app.schemas.settings_deals import DealsSettings

STORED = {"lost_reasons": ["Дорого", "Другое"], "currency": "USD"}


def test_stored_value_of_the_old_schema_is_read_without_losing_the_currency() -> None:
    cfg = DealsSettings.model_validate(STORED, context={"lenient": True})
    assert cfg.currency == "USD"
    assert not hasattr(cfg, "lost_reasons")


def test_the_form_cannot_write_the_removed_key() -> None:
    with pytest.raises(ValidationError):
        DealsSettings.model_validate(STORED)


def test_schema_offers_only_the_currency() -> None:
    assert list(DealsSettings.model_json_schema()["properties"]) == ["currency"]
