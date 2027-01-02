"""Модели Admin · Оргструктура и Ролевая матрица — схемы `Employee*` и `Role*` из
packages/contracts/openapi/platform-bff.yaml (0.3.0) и перевод пользователя и роли CRM в них."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal, cast, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.rbac_generated import RestrictedField
from app.schemas import AccessFlags, RoleId, RoleRef, initials_of
from app.schemas_mail_delivery import AccessMail
from app.schemas_profile import (
    DeputyPeriod,
    DeputyUpdate,
    PositionNames,
    avatar_url,
    position_names_of,
)

EmployeeStatus = Literal["active", "invited", "disabled"]
ErpSyncState = Literal["ok", "pending", "error", "not_applicable"]
# Telegram сотрудника: привязан и бот может писать / не привязан / привязан, но сообщения не доходят
# («Старт» не нажат или бот заблокирован — CRM отметила `tg_dm_failed_at`).
TelegramLinkState = Literal["linked", "not_linked", "blocked"]
# Почему не доходит (TG-SIGNAL-FALLBACK): бот не запущен / сотрудник остановил бота / прочее.
TelegramRefusalReason = Literal["not_started", "blocked", "other"]
TelegramCheckReason = Literal[
    "not_started", "blocked", "other", "not_linked", "bot_off", "inactive", "temporary"
]
AccessLevel = Literal["full", "read"]

_EMAIL = r"^[^@\s]+@[^@\s]+$"
_MAX_TEXT = 120
_ERP_SYNC: frozenset[str] = frozenset({"ok", "pending", "error", "not_applicable"})


def _unique(ids: list[str] | None) -> list[str] | None:
    if ids is not None and len(set(ids)) != len(ids):
        raise ValueError("роли не должны повторяться")
    return ids


class Employee(BaseModel):
    id: str
    name: str
    initials: str = Field(max_length=3)
    email: str
    position: str | None = Field(default=None, max_length=_MAX_TEXT)
    # DM-POSITIONS-1: код должности справочника ERP и её названия (если выбрана из справочника);
    # `position` — название на вашем языке либо прежняя строка.
    position_code: str | None = None
    position_names: PositionNames | None = None
    roles: list[RoleRef]
    access: AccessFlags
    status: EmployeeStatus
    telegram_linked: bool
    # СОТР-1: три состояния вместо одного «есть / нет»; `telegram_linked` остаётся (есть привязка).
    telegram: TelegramLinkState
    # TG-SIGNAL-FALLBACK: причина отказа при `telegram = blocked`; нет причины — поля нет
    telegram_reason: TelegramRefusalReason | None = None
    # СОТР-1: замещение, которое поставил сам сотрудник или администратор (имя — как в профиле)
    deputy: DeputyPeriod | None = None
    erp_sync: ErpSyncState
    erp_sync_error: str | None = None
    # СУЩ-3: фото сотрудника (адрес на BFF с версией); отключённому не отдаётся — инициалы
    avatar_url: str | None = None
    # ДОСТ-1п: служебная учётная запись — в списке с меткой, в командных экранах её нет
    is_service: bool = False
    # ТЕСТ-2: у сотрудника включено «Показывать тестовые» — в списке одна малая отметка
    show_test: bool = False
    # Подсказка экрану (ADR-0033 п. 6): читающий может менять сотрудника; `false` — действия над ним
    # затеняются. Нет поля — не считалось (после записи). Отказ при записи решает CRM.
    can_manage: bool | None = None
    # Владелец платформы (пометка на человеке, ADR-0033 п. 5)
    is_owner: bool = False
    # SEND-TRUE-1: последнее письмо со ссылкой входа, пока ссылка действует
    access_mail: AccessMail | None = None


class EmployeeList(BaseModel):
    items: list[Employee]


class EmployeeInvite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254, pattern=_EMAIL)
    name: str = Field(min_length=1, max_length=_MAX_TEXT)
    position: str | None = Field(default=None, max_length=_MAX_TEXT)
    position_code: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]*$", max_length=50)
    role_ids: list[RoleId] = Field(min_length=1)

    @field_validator("role_ids")
    @classmethod
    def _roles_unique(cls, ids: list[str]) -> list[str]:
        return _unique(ids) or ids

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, name: str) -> str:
        if not name.strip():
            raise ValueError("имя не может быть пустым")
        return name.strip()


class EmployeeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_ids: list[RoleId] | None = None
    position: str | None = Field(default=None, max_length=_MAX_TEXT)
    # Должность из справочника ERP; пустая строка снимает её (прежняя строка остаётся)
    position_code: str | None = Field(default=None, pattern=r"^([a-z][a-z0-9_-]*)?$", max_length=50)
    is_active: bool | None = None
    is_service: bool | None = None
    transfer_to_user_id: str | None = Field(default=None, pattern=r"^[1-9][0-9]*$")
    # СОТР-1: замещение за сотрудника (тот же период, что в профиле); явный `null` снимает его
    deputy: DeputyUpdate | None = None

    @field_validator("role_ids")
    @classmethod
    def _roles_unique(cls, ids: list[str] | None) -> list[str] | None:
        return _unique(ids)

    @model_validator(mode="after")
    def _not_empty(self) -> "EmployeeUpdate":
        if not self.model_fields_set:
            raise ValueError("укажите хотя бы одно поле")
        if "deputy" in self.model_fields_set and len(self.model_fields_set) > 1:
            raise ValueError("замещение ставится отдельным запросом, без других полей")
        for name in (
            "role_ids",
            "position",
            "position_code",
            "is_active",
            "is_service",
            "transfer_to_user_id",
        ):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("поле не может быть пустым")
        return self


def status_of(user: dict[str, Any]) -> EmployeeStatus:
    """Статус по полям CRM: отключён — `is_active = false`; приглашён — пароль ещё временный."""
    if not user.get("is_active", True):
        return "disabled"
    if user.get("must_change_password"):
        return "invited"
    return "active"


def role_refs(user: dict[str, Any]) -> list[RoleRef]:
    """Роли из `platform_role_refs` CRM (названия — данные); битые записи пропускаются."""
    refs: list[RoleRef] = []
    for raw in user.get("platform_role_refs") or []:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), int):
            continue
        refs.append(
            RoleRef(
                id=str(raw["id"]),
                name=str(raw.get("name") or ""),
                system=bool(raw.get("system")),
                code=raw.get("code") if isinstance(raw.get("code"), str) else None,
            )
        )
    return refs


def telegram_state(user: dict[str, Any]) -> TelegramLinkState:
    """Привязка и доставка по полям CRM: привязан, отказа нет — `linked`; отказ — `blocked`."""
    if user.get("tg_user_id") is None:
        return "not_linked"
    return "blocked" if user.get("tg_dm_failed_at") else "linked"


def telegram_reason(user: dict[str, Any]) -> TelegramRefusalReason | None:
    """Причина отказа Telegram из CRM; только при отметке «не доходит»."""
    if user.get("tg_user_id") is None or not user.get("tg_dm_failed_at"):
        return None
    reason = user.get("tg_dm_failed_reason")
    return (
        cast(TelegramRefusalReason, reason) if reason in get_args(TelegramRefusalReason) else None
    )


class WebLeadSignalState(BaseModel):
    web_lead_reaches_nobody: bool
    recipients: int = Field(ge=0)
    in_telegram: int = Field(ge=0)
    no_responsible: bool
    responsible_invited: bool


class TelegramCheckResult(BaseModel):
    delivered: bool
    reason: TelegramCheckReason | None = None
    checked_at: datetime


def deputy_of(user: dict[str, Any], names: Mapping[str, str] | None = None) -> DeputyPeriod | None:
    """Замещение из полей CRM; имя — из `names` (id -> имя), иначе пусто."""
    who, start, end = user.get("deputy_user_id"), user.get("deputy_from"), user.get("deputy_to")
    if not (who and start and end):
        return None
    return DeputyPeriod(
        user_id=str(who),
        name=str((names or {}).get(str(who)) or user.get("deputy_name") or ""),
        date_from=str(start),
        date_to=str(end),
    )


def to_employee(user: dict[str, Any], names: Mapping[str, str] | None = None) -> Employee:
    """Пользователь CRM -> сотрудник Платформы. Решений здесь нет: только перевод полей.

    `erp_sync` и `erp_sync_error` — итог провижининга ERP из CRM (R-1, Q-PLT-15-1 п. 2).
    """
    name = str(user.get("full_name") or "")
    email = str(user["email"])
    access = {str(a) for a in user.get("platform_access") or ["crm"]}
    position = str(user.get("position") or "").strip() or None
    sync = str(user.get("erp_sync") or "")
    error = user.get("erp_sync_error")
    version = user.get("avatar_version")
    return Employee(
        id=str(user["id"]),
        name=name,
        initials=initials_of(name, email),
        email=email,
        position=position,
        position_code=str(user.get("position_code") or "") or None,
        position_names=position_names_of(user.get("position_names")),
        roles=role_refs(user),
        access=AccessFlags(crm="crm" in access, erp="erp" in access),
        status=status_of(user),
        telegram_linked=user.get("tg_user_id") is not None,
        telegram=telegram_state(user),
        telegram_reason=telegram_reason(user),
        deputy=deputy_of(user, names),
        # Статус считает CRM по факту; без поля — «не применимо», а не выдуманное «ок» (СЦ-8).
        erp_sync=cast(ErpSyncState, sync if sync in _ERP_SYNC else "not_applicable"),
        erp_sync_error=str(error) if isinstance(error, str) and error else None,
        avatar_url=avatar_url(user["id"], version if isinstance(version, int) else None)
        if user.get("is_active", True)
        else None,
        is_service=bool(user.get("is_service")),
        show_test=bool(user.get("show_test")),
        can_manage=user["can_manage"] if isinstance(user.get("can_manage"), bool) else None,
        is_owner=bool(user.get("is_platform_owner")),
        access_mail=AccessMail.model_validate(user["access_mail"])
        if user.get("access_mail")
        else None,
    )


# --- Admin · Ролевая матрица -------------------------------------------------------------------


class Role(BaseModel):
    id: str
    name: str
    description: str
    system: bool
    code: str | None = None
    # Растёт при каждом изменении; PATCH присылает прочитанную (иначе 409 `role_version_conflict`).
    version: int = Field(ge=1)
    access: dict[str, AccessLevel]
    restricted_fields: list[RestrictedField]
    employees: int = Field(ge=0)
    updated_at: datetime
    # Подсказка экрану (ADR-0033 п. 6): читающий может выдать набор; `false` — набор затеняется.
    # Нет поля — не считалось. Отказ при записи решает CRM.
    can_grant: bool | None = None
    # Подсказка экрану: читающий может менять набор (его держат не выше его уровня); `false` — форма
    # набора затеняется с причиной. Нет поля — не считалось. Отказ при записи решает CRM.
    can_edit: bool | None = None
    # Набор даёт пометку «владелец платформы»; экран отличает его по признаку, а не по коду
    grants_owner: bool = False


class RoleList(BaseModel):
    items: list[Role]


class RoleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=_MAX_TEXT)
    description: str | None = Field(default=None, max_length=1000)
    access: dict[str, AccessLevel]
    restricted_fields: list[RestrictedField]

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, name: str) -> str:
        if not name.strip():
            raise ValueError("название не может быть пустым")
        return name.strip()


class RoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Версия роли, которую видел клиент (оптимистическая блокировка, 0.4.0).
    version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=_MAX_TEXT)
    description: str | None = Field(default=None, max_length=1000)
    access: dict[str, AccessLevel] | None = None
    restricted_fields: list[RestrictedField] | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> "RoleUpdate":
        if not self.model_fields_set - {"version"}:
            raise ValueError("укажите хотя бы одно поле")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError("поле не может быть пустым")
        if self.name is not None and not self.name.strip():
            raise ValueError("название не может быть пустым")
        return self


class RolePreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: RoleId | None = None
    access: dict[str, AccessLevel] | None = None
    restricted_fields: list[RestrictedField] | None = None


class SectionLevel(BaseModel):
    resource: str
    level: AccessLevel


class PersonRefOut(BaseModel):
    id: str
    name: str
    initials: str = Field(max_length=3)


class RoleImpact(BaseModel):
    employee: PersonRefOut
    gained: list[SectionLevel]
    lost: list[SectionLevel]
    fields_gained: list[RestrictedField]
    fields_lost: list[RestrictedField]


class RolePreview(BaseModel):
    role_id: str | None
    employees_total: int = Field(ge=0)
    employees: list[RoleImpact]
    gained: list[SectionLevel]
    lost: list[SectionLevel]
    fields_gained: list[RestrictedField]
    fields_lost: list[RestrictedField]


def to_role(raw: dict[str, Any]) -> Role:
    """Роль CRM (`/api/v1/platform-roles`) -> роль контракта BFF."""
    return Role(
        id=str(raw["id"]),
        name=str(raw["name"]),
        description=str(raw.get("description") or ""),
        system=bool(raw.get("is_system")),
        code=raw.get("code") or None,
        version=int(raw.get("version") or 1),
        access=dict(raw.get("access") or {}),
        restricted_fields=list(raw.get("restricted_fields") or []),
        employees=int(raw.get("employees") or 0),
        updated_at=raw["updated_at"],
        can_grant=raw["can_grant"] if isinstance(raw.get("can_grant"), bool) else None,
        can_edit=raw["can_edit"] if isinstance(raw.get("can_edit"), bool) else None,
        grants_owner=bool(raw.get("grants_owner")),
    )


def _levels(rows: Any) -> list[SectionLevel]:
    return [SectionLevel.model_validate(r) for r in rows or []]


def to_preview(raw: dict[str, Any]) -> RolePreview:
    """Предпросмотр CRM -> контракт BFF (сотрудник — `PersonRef`)."""
    impacts = []
    for e in raw.get("employees") or []:
        name = str(e.get("full_name") or "")
        impacts.append(
            RoleImpact(
                employee=PersonRefOut(
                    id=str(e["user_id"]), name=name, initials=initials_of(name, name or "?")
                ),
                gained=_levels(e.get("gained")),
                lost=_levels(e.get("lost")),
                fields_gained=list(e.get("fields_gained") or []),
                fields_lost=list(e.get("fields_lost") or []),
            )
        )
    role_id = raw.get("role_id")
    return RolePreview(
        role_id=str(role_id) if role_id is not None else None,
        employees_total=int(raw.get("employees_total") or 0),
        employees=impacts,
        gained=_levels(raw.get("gained")),
        lost=_levels(raw.get("lost")),
        fields_gained=list(raw.get("fields_gained") or []),
        fields_lost=list(raw.get("fields_lost") or []),
    )
