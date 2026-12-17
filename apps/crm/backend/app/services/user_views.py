"""Срезы пользователя для сервиса и API (вынесено из `services/users.py`, ≤ 400 строк)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from app.domain.erp_sync import AccessState, erp_sync_status
from app.domain.platform_roles import (
    BaseRolesNotExpressibleError,
    base_roles_adds,
    matrix_from_base_roles,
)
from app.models.auth import User
from app.models.platform_roles import PlatformRole
from app.services.user_platform import RoleRef, leads_handled, role_refs


@dataclass(frozen=True, slots=True)
class PersonalAccess:
    access: dict[str, str]
    restricted_fields: list[str]
    version: int


@dataclass(frozen=True, slots=True)
class UserView:
    id: int
    email: str
    full_name: str
    roles: list[str]
    is_active: bool
    tg_user_id: int | None
    must_change_password: bool
    ui_mode: str
    notify_system: bool = True
    notify_leads: bool = True
    notify_decisions: bool = True
    notify_tasks: bool = False
    tg_dm_failed_at: datetime | None = None
    tg_dm_failed_reason: str | None = None
    platform_access: list[str] = field(default_factory=lambda: ["crm"])
    erp_role_codes: list[str] = field(default_factory=list)
    platform_role_ids: list[int] = field(default_factory=list)
    platform_role_refs: list[RoleRef] = field(default_factory=list)
    is_platform_owner: bool = False
    applied_set_id: int | None = None
    position: str | None = None
    # DM-POSITIONS-1: код должности справочника ERP; названия на трёх языках — из сохранённой копии
    # (`None`, пока должность не выбрана из справочника или копии нет).
    position_code: str | None = None
    position_names: dict[str, str] | None = None
    is_service: bool = False
    language: str = "ru"
    # Ведёт лиды (`user_platform.leads_handled`); отдаётся только в `/me`.
    handles_leads: bool = False
    erp_sync: str = "not_applicable"
    erp_sync_error: str | None = None
    # Факт выдачи доступа в ERP (`users.erp_provisioned_at` не пуст) — основание статуса «ок».
    erp_provisioned: bool = False
    # Профиль, который правит сам сотрудник (W15-H6).
    phone: str | None = None
    timezone: str = "Asia/Tashkent"
    email_signature: str | None = None
    show_test: bool = False
    tg_username: str | None = None
    # Метка времени замены фото (секунды epoch): версия адреса картинки; None — фото нет.
    avatar_version: int | None = None
    deputy_user_id: int | None = None
    deputy_from: date | None = None
    deputy_to: date | None = None
    # Приветствие и тур первого входа закрыты (W15-H7); у существующих сотрудников — сразу True.
    onboarding_done: bool = True
    # «Что нового» (W-REL): до какой записи показано окно и открыт раздел; None — ничего.
    whats_new_shown: str | None = None
    whats_new_read: str | None = None
    # Подсказка экрану: может ли читающий менять этого сотрудника (правило ADR-0033 п. 6); `None` —
    # не считалось. Решает сервер при записи, признак его не заменяет.
    can_manage: bool | None = None
    # Личная строка прав: действующая матрица и версия (`PUT /users/{id}/access`); нет её — None.
    personal_access: "PersonalAccess | None" = None
    # Личной строки нет: матрица по базовым ролям CRM с версией 0 (запись заведёт строку)
    derived_access: "PersonalAccess | None" = None
    derived_access_refusal: str | None = None
    # Что добавит заведение строки сверх прежних прав (ключи для экрана); пусто — ничего.
    derived_adds: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class UserPatch:
    full_name: str | None = None
    roles: list[str] | None = None
    is_active: bool | None = None
    tg_user_id: int | None = None
    clear_tg_user_id: bool = False
    transfer_to_user_id: int | None = None
    platform_access: Sequence[str] | None = None
    erp_role_codes: Sequence[str] | None = None
    # Роли Платформы по id: `None` — не менять; пустой набор — 422 `roles_required` (R3-D-1).
    platform_role_ids: Sequence[int] | None = None
    position: str | None = None  # `""` очищает
    # Код должности из справочника ERP (DM-POSITIONS-1): `""` снимает код, `None` — не менять.
    # Сервис проверяет
    # код по справочнику и подставляет `position` — русское название как снимок.
    position_code: str | None = None
    language: str | None = None  # ru|uz|en (CRM-01b); None — не менять
    is_service: bool | None = None  # служебная учётная запись; None — не менять


def _derived_of(user: User, roles: list[str]) -> tuple[PersonalAccess | None, str | None]:
    """Матрица, которую заведёт первая запись (версия 0), либо причина, почему лениво строку
    завести нельзя (`admin` CRM, роли ERP): тогда права меняют набором ролей."""
    try:
        access, fields = matrix_from_base_roles(
            roles, list(user.erp_role_codes or []), user.platform_access or ["crm"]
        )
    except BaseRolesNotExpressibleError as exc:
        return None, exc.reason
    return PersonalAccess(access, fields, 0), None


def view_of(
    user: User,
    roles: list[str],
    platform: Sequence[PlatformRole] = (),
    *,
    erp_pending: bool = False,
    personal: PlatformRole | None = None,
) -> UserView:
    access = list(user.platform_access or ["crm"])
    derived = _derived_of(user, roles) if personal is None else (None, None)
    return UserView(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        roles=roles,
        is_active=user.is_active,
        tg_user_id=user.tg_user_id,
        must_change_password=user.must_change_password,
        ui_mode=user.ui_mode,
        notify_system=user.notify_system,
        notify_leads=user.notify_leads,
        notify_decisions=user.notify_decisions,
        notify_tasks=user.notify_tasks,
        tg_dm_failed_at=user.tg_dm_failed_at,
        tg_dm_failed_reason=user.tg_dm_failed_reason,
        platform_access=access,
        erp_role_codes=list(user.erp_role_codes or []),
        platform_role_ids=[r.id for r in platform],
        platform_role_refs=role_refs(platform),
        is_platform_owner=bool(user.is_platform_owner),
        applied_set_id=user.applied_set_id,
        position=user.position,
        position_code=user.position_code,
        is_service=user.is_service,
        language=user.language,
        handles_leads=leads_handled(
            [personal] if personal is not None else platform or None, roles
        ),
        erp_sync=erp_sync_status(
            has_erp="erp" in access,
            is_active=user.is_active,
            error=user.erp_sync_error,
            pending=erp_pending,
            provisioned=user.erp_provisioned_at is not None,
        ),
        erp_sync_error=user.erp_sync_error,
        erp_provisioned=user.erp_provisioned_at is not None,
        phone=user.phone,
        timezone=user.timezone,
        email_signature=user.email_signature,
        show_test=user.show_test,
        tg_username=user.tg_username,
        avatar_version=(
            int(user.avatar_updated_at.timestamp())
            if user.avatar_key and user.avatar_updated_at
            else None
        ),
        deputy_user_id=user.deputy_user_id,
        deputy_from=user.deputy_from,
        deputy_to=user.deputy_to,
        onboarding_done=user.onboarding_done_at is not None,
        whats_new_shown=user.whats_new_shown,
        whats_new_read=user.whats_new_read,
        personal_access=(
            None
            if personal is None
            else PersonalAccess(
                dict(personal.access), list(personal.restricted_fields), personal.version
            )
        ),
        derived_access=derived[0],
        derived_access_refusal=derived[1],
        derived_adds=(
            base_roles_adds(roles, user.platform_access or ["crm"])
            if derived[0] is not None
            else []
        ),
    )


def access_state_of(view: UserView) -> AccessState:
    return AccessState(
        platform_access=tuple(view.platform_access),
        is_active=view.is_active,
        roles=tuple(view.roles),
        full_name=view.full_name,
        erp_role_codes=tuple(view.erp_role_codes),
        platform_role_ids=tuple(view.platform_role_ids),
        is_service=view.is_service,
        position_code=view.position_code,
        position=view.position,
    )


def audit_of(view: UserView) -> dict[str, object]:
    return {
        "email": view.email,
        "full_name": view.full_name,
        "roles": view.roles,
        "is_active": view.is_active,
        "tg_user_id": view.tg_user_id,
        "platform_access": view.platform_access,
        "erp_role_codes": view.erp_role_codes,
        "platform_role_ids": view.platform_role_ids,
        "platform_role_names": [r.name for r in view.platform_role_refs],
        "position": view.position,
        "position_code": view.position_code,
        "is_service": view.is_service,
        "language": view.language,
    }
