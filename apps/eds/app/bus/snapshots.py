"""Снимок сотрудника из событий `uz.railtech.identity.user.*.v1` — терпимое чтение (L10).

Модели `rt_contracts` не используются намеренно: поля `user.permissions.eds` (волна 12, E1) и
`user.permissions.sections` (D1-8) аддитивные и необязательные, а читатель обязан работать и со старым CRM
(поля нет), и с новым (есть, возможны новые коды).
Лишние поля игнорируются; неверный тип или нет обязательного поля — ошибка обработчика (автоповтор, затем `failed`).
"""

from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class Permissions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    eds: list[str] = Field(default_factory=list)
    # Разделы каталога сотрудника и уровень (`full`/`read`), D1-8: нужны проверке зоны исполнителя резолюции.
    sections: dict[str, str] = Field(default_factory=dict)


class Deputy(BaseModel):
    """`user.deputy` (аддитивно, SIGN-2): замещение на период. Заместитель получает задачи подписи, прав не получает.
    `crm_user_id = null` — период задан, заместителя нет (его отключили): держатель остаётся на месте."""

    model_config = ConfigDict(extra="ignore")

    crm_user_id: int | None = None
    date_from: date
    date_to: date


class UserSnapshot(BaseModel):
    """`data.user` событий `user.created` и `user.updated`."""

    model_config = ConfigDict(extra="ignore")

    crm_user_id: int
    email: str
    full_name: str
    position: str | None = None
    language: Literal["ru", "uz", "en"] = "ru"
    is_active: bool
    # Нет поля — не служебная (снимок до RESP-2).
    is_service: bool = False
    permissions: Permissions | None = None
    # Нет поля или `null` — замещения нет (CRM до SIGN-2 поле не публикует).
    deputy: Deputy | None = None
    updated_at: AwareDatetime

    @property
    def permissions_eds(self) -> list[str]:
        """Права EDS по снимку; поля нет (CRM без `permissions.eds`) — доступа нет."""
        return sorted(set(self.permissions.eds)) if self.permissions is not None else []

    @property
    def sections(self) -> dict[str, str]:
        """Разделы каталога по снимку; поля нет (снимок до D1-8) — разделов нет: зону не подтвердить."""
        return dict(self.permissions.sections) if self.permissions is not None else {}


class UserEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user: UserSnapshot


class UserDeactivated(BaseModel):
    """`data` события `user.deactivated`."""

    model_config = ConfigDict(extra="ignore")

    crm_user_id: int
    # RESP-3b: кому CRM передала работу отключённого (необязательно: поле добавлено без смены версии события)
    transfer_to_crm_user_id: int | None = None


def parse_time(value: str) -> datetime:
    """Время конверта (RFC 3339, `Z`) → aware datetime."""
    return datetime.fromisoformat(value)


class AiPolicyActor(BaseModel):
    model_config = ConfigDict(extra="ignore")

    crm_user_id: int | None = None


class AiPolicyChanged(BaseModel):
    """`data` события `crm.ai_policy.changed`: политика защиты данных для ИИ («Деловая» / «Строгая»)."""

    model_config = ConfigDict(extra="ignore")

    pii_policy: str
    changed_at: AwareDatetime
    actor: AiPolicyActor = Field(default_factory=AiPolicyActor)

    @property
    def crm_user_id(self) -> int | None:
        return self.actor.crm_user_id
