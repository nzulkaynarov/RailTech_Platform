"""Тело события ERP `uz.railtech.erp.numbering.updated.v1` (SET-01); схема — `packages/contracts/events/erp/`.

Терпимое чтение: лишние поля игнорируются, неверный тип — ошибка обработчика (автоповтор, затем `failed`).
"""

from pydantic import BaseModel, ConfigDict, Field


class KindSetting(BaseModel):
    model_config = ConfigDict(extra="ignore")

    label: str | None = None
    template: str | None = None


class NumberingUpdated(BaseModel):
    model_config = ConfigDict(extra="ignore")

    registry: dict[str, KindSetting] = Field(default_factory=dict)
