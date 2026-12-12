"""DTO сделок (Q-013, ADR-0019)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.close_reasons import CloseReasonOption

DealStageName = Literal["open", "won", "lost"]


class DealOut(BaseModel):
    id: int
    client_id: int | None
    client_name: str | None = None
    lead_id: int | None
    title: str
    product_key: str | None
    amount: Decimal | None
    currency: str
    stage: DealStageName
    expected_close_date: date | None
    closed_at: datetime | None
    lost_reason: str | None
    lost_reason_code: str | None = None
    owner_user_id: int | None
    owner_name: str | None = None
    created_at: datetime
    erp_deal_id: int | None = None
    external_stage: str | None = None
    # «Создать заявку» (W16-D1-2, CRM-03): заявка CRM и её передача в ERP; номер ЗВ/ПР — из ERP.
    erp_number: str | None = None
    request_summary: str | None = None
    request_urgency: Literal["normal", "urgent"] | None = None
    request_contact_id: int | None = None
    request_letter_file_id: uuid.UUID | None = None
    erp_request_status: Literal["pending", "done", "failed"] | None = None
    erp_request_error: str | None = None


class DealCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    client_id: int | None = None
    lead_id: int | None = None
    product_key: str | None = Field(default=None, max_length=64)
    amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    expected_close_date: date | None = None
    owner_user_id: int | None = None


class DealUpdate(BaseModel):
    """Только переданные поля меняются; `stage=lost` без причины → код OTHER."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    product_key: str | None = Field(default=None, max_length=64)
    amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    stage: DealStageName | None = None
    expected_close_date: date | None = None
    lost_reason: str | None = Field(
        default=None,
        max_length=120,
        description="Код причины из справочника ERP (или подпись прежней версии)",
    )
    owner_user_id: int | None = None


class ReasonCount(BaseModel):
    reason: str
    count: int
    amount: Decimal


class CurrencySum(BaseModel):
    currency: str
    amount: Decimal


class DealDay(BaseModel):
    """Сделок закрыто за день (по часовому поясу команды): выиграно и проиграно."""

    day: date
    won: int
    lost: int


class DealsSummary(BaseModel):
    days: int
    won_count: int
    won_amounts: list[CurrencySum]
    won_without_amount: int = 0
    """Выигранные сделки без суммы: дашборд не выдаёт частичную сумму за полную."""
    lost_count: int
    lost_by_reason: list[ReasonCount]
    open_count: int
    daily: list[DealDay] = Field(
        default_factory=list, description="Выиграно/проиграно по дням периода, без пропусков"
    )


class DealOptions(BaseModel):
    """Справочник для форм: причины отказа и валюта по умолчанию из настройки `deals`."""

    reasons: list[CloseReasonOption] = Field(
        default_factory=list, description="Причины отказа: справочник ERP, значения «для лида»"
    )
    lost_reasons: list[str] = Field(
        description="Устарело: русские подписи `reasons`, остаётся для клиентов прежней версии",
    )
    currency: str
