"""Модели действий над лидом (LH-1, контракт platform-bff.yaml, теги `messages` и `leads`): закрыть,
передать коллеге, отбросить, открыть заново, «Принято к сведению», отложить, правка контактов.

Тела проверяются как в контракте (`additionalProperties: false`); решения о допустимости действия —
у CRM, BFF переводит словарь (номер лида `L-NNNN`, сотрудник — id строкой, срок отложения — из
имени периода) и ошибки.
"""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas_crm_leads import LEAD_PATTERN, LostReasonNames

DiscardKind = Literal["spam", "test", "duplicate"]
SnoozePeriod = Literal["hour", "day", "three_days"]


class CloseLeadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["won", "lost"]
    # Код причины из `reasons` окна «Закрыть» (справочник ERP)
    lost_reason: str | None = Field(default=None, max_length=120)
    reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _lost_needs_a_reason(self) -> Self:
        if self.outcome == "lost" and not (self.lost_reason or "").strip():
            raise ValueError("lost_reason is required for an outcome of lost")
        return self


class AssignLeadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(pattern=r"^\d{1,12}$")


class DiscardLeadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: DiscardKind
    duplicate_of: str | None = Field(default=None, pattern=LEAD_PATTERN)

    @model_validator(mode="after")
    def _duplicate_points_to_a_lead(self) -> Self:
        if (self.kind == "duplicate") != (self.duplicate_of is not None):
            raise ValueError("duplicate_of is given for a duplicate and only for it")
        return self


class HandLeadToPartnerIn(BaseModel):
    """LEAD-CLOSE-2: «Передан партнёру»; `partner` — id компании ERP, её роль проверяет BFF."""

    model_config = ConfigDict(extra="forbid")

    partner: str = Field(pattern=r"^[0-9]{1,18}$")
    comment: str | None = Field(default=None, max_length=500)


class HandedLeadRow(BaseModel):
    lead: str
    name: str
    handed_at: datetime
    comment: str | None = None


class HandedLeadRows(BaseModel):
    items: list[HandedLeadRow]


class SnoozeLeadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: SnoozePeriod


class CloseReasonOption(BaseModel):
    """Причина отказа из справочника ERP: код хранится в записи, подпись — на языке интерфейса."""

    code: str
    name: LostReasonNames
    requires_comment: bool = False


class CloseOptions(BaseModel):
    reasons: list[CloseReasonOption] = Field(default_factory=list)
    # Устарело: русские подписи `reasons`; поле остаётся для клиентов прежней версии
    lost_reasons: list[str] = Field()
    won_by_erp: bool


class LeadContactsIn(BaseModel):
    """Названные поля меняются, пропущенные не трогаются (`model_fields_set`)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=255)
    company: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("name a field to change")
        return self


class LeadDuplicate(BaseModel):
    kind: Literal["lead", "client"]
    lead: str | None
    client_id: int | None
    name: str
    field: Literal["phone", "email"]


class LeadContactsSaved(BaseModel):
    duplicates: list[LeadDuplicate]
