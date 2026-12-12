"""Настройка `deals`: валюта новых сделок (Q-013, ADR-0019).

Причины отказа лида — не здесь: справочник один, в ERP (REF-08, DM-CLOSE-REASONS-1); CRM хранит код.
"""

from typing import Any

from pydantic import Field, ValidationInfo, model_validator

from app.schemas.settings_base import StrictModel

# Ключ прежней схемы (список строк причин): сохранённое читается терпимо, форма — строго (422).
LEGACY_DEALS_KEYS = frozenset({"lost_reasons"})


class DealsSettings(StrictModel):
    """Валюта новых сделок (Q-013, ADR-0019)."""

    currency: str = Field(default="UZS", pattern="^[A-Z]{3}$")

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_keys(cls, data: Any, info: ValidationInfo) -> Any:
        """Сохранённое прежней схемы читается без `lost_reasons`: валюта не теряется."""
        if (info.context or {}).get("lenient") and isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in LEGACY_DEALS_KEYS}
        return data
