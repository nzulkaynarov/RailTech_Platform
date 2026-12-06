"""Схемы очереди запросов на смену реквизитов контрагента (FX-4, тег `eds-payments`)."""

import datetime as dt
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas_partner_applications import OnBehalfChannel, PartnerOnBehalfSource, to_on_behalf

BankChangeStatus = Literal["pending", "approved", "rejected"]


class BankChangeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    company_id: str
    company_name: str
    company_inn: str
    company_phone: str = ""
    company_archived: bool
    status: BankChangeStatus
    stale: bool
    old_bank_details: str
    new_bank_details: str
    requested_by_name: str
    requested_by_email: str
    requested_ip: str | None
    # ПАРТНЁР-ЗАМЕЧАНИЯ: счёт внёс сотрудник со слов партнёра; `None` — запрос из Кабинета
    on_behalf: PartnerOnBehalfSource | None = None
    created_at: str
    decided_at: str | None
    decided_by_name: str | None
    reject_reason: str | None


class BankChangeList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[BankChangeItem]
    pending_count: int


class BankChangeRejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1000)


class PartnerBankAccountOnBehalfRequest(BaseModel):
    """Новый счёт партнёра или клиента со слов: канал, кто сообщил, дата (не позже сегодня)."""

    model_config = ConfigDict(extra="forbid")

    source: OnBehalfChannel
    person: str = Field(min_length=1, max_length=200)
    occurred_on: dt.date
    comment: str | None = Field(default=None, max_length=2000)
    # КЛИЕНТ-ЗАМЕЧАНИЯ: чей счёт — партнёра (по умолчанию) или клиента; право проверяет ERP
    party: Literal["partner", "client"] = "partner"
    bank_country: str | None = Field(default=None, max_length=2)
    holder_name: str | None = Field(default=None, max_length=255)
    holder_name_latin: str | None = Field(default=None, max_length=140)
    bank_name: str | None = Field(default=None, max_length=255)
    bank_address: str | None = Field(default=None, max_length=255)
    mfo: str | None = Field(default=None, max_length=15)
    account: str = Field(min_length=1, max_length=50)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    swift: str | None = Field(default=None, max_length=11)
    intermediary_swift: str | None = Field(default=None, max_length=11)
    intermediary_account: str | None = Field(default=None, max_length=50)

    def for_erp(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


def to_item(raw: Mapping[str, Any]) -> BankChangeItem:
    return BankChangeItem(
        **{
            **raw,
            "id": str(raw["id"]),
            "company_id": str(raw["company_id"]),
            "on_behalf": to_on_behalf(raw.get("on_behalf")),
        }
    )


def to_list(raw: Mapping[str, Any]) -> BankChangeList:
    return BankChangeList(
        items=[to_item(item) for item in raw["items"]], pending_count=raw["pending_count"]
    )
