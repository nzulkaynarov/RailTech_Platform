"""Снимки сущностей CRM для событий шины (event-carried state transfer, CONTRACTS §9, L11).

Подписчик заменяет свою проекцию снимком целиком, поэтому снимок полный и в канонической форме:
телефоны — E.164, почта — нижний регистр, длины — по схеме. Издатель шины проверяет `data` строго
(`additionalProperties: false`), и один неудачный старый телефон в карточке не должен ронять
изменение клиента: значение, которое не приводится к виду схемы, не публикуется (`None` у
необязательных полей, обрезка у строк), а в лог пишется предупреждение без самого значения.

`updated_at` берётся из базы после `flush`: его ведёт триггер `set_updated_at`, и значение в объекте
после UPDATE устарело (в async-сессии обращение к просроченному атрибуту — `MissingGreenlet`).
"""

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.lead_sources import normalize_phone_e164
from app.domain.platform_roles import (
    PUBLISHED_SECTION_PREFIXES,
    RoleGrant,
    eds_permissions_of,
    merge_access,
)
from app.domain.platform_roles_generated import ROLE_ACCESS, SYSTEM_ROLE_CODES
from app.domain.staff_positions import display as position_display
from app.domain.staff_positions import find as find_position
from app.models.auth import User
from app.models.clients import Client, ClientContact
from app.models.leads import Lead, TelegramIdentity
from app.models.platform_roles import PlatformRole
from app.repositories import platform_roles as platform_roles_repo
from app.security.audit import Actor
from app.services.staff_positions import copy_in

logger = structlog.get_logger(__name__)

_PHONE: Final = re.compile(r"^\+[1-9][0-9]{6,14}$")
_EMAIL: Final = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ROLE_CODE: Final = re.compile(r"^[A-Z][A-Z0-9_]*$")
_LANGUAGES: Final = frozenset({"ru", "uz", "en"})
_LEAD_STAGES: Final = frozenset(
    {
        "new",
        "engaged",
        "qualified",
        "handoff",
        "in_progress",
        "won",
        "customer",
        "lost",
        "unresponsive",
    }
)
_LEAD_SOURCES: Final = frozenset({"telegram", "web", "phone", "email", "referral", "sandbox"})
#: Источники CRM вне перечня `LeadSource` v1 (ADR-0016: новое значение — только `lead.*.v2`):
#: в `source` — ближайший канал перечня, точный источник — в `source_detail` (CHAT-1: лид-якорь
#: чата кабинета — веб-канал `web`).
_LEAD_SOURCE_DETAIL: Final = {"cabinet": "web", "group": "telegram"}
_TEMPLATE_PREFIX: Final = "tpl:"


def clip(value: str | None, limit: int) -> str | None:
    """Строка без краёв, не длиннее схемы; пусто — `None`."""
    text = (value or "").strip()
    return text[:limit] or None


def required_text(value: str | None, limit: int, *, fallback: str = "—") -> str:
    """Обязательная строка схемы (`minLength: 1`): пустое имя не роняет публикацию."""
    return clip(value, limit) or fallback


def clean_phone(value: str | None) -> str | None:
    """Телефон в E.164 по схеме; не приводится — `None`."""
    raw = (value or "").strip()
    if not raw:
        return None
    phone = normalize_phone_e164(raw)
    if phone is None or not _PHONE.fullmatch(phone):
        logger.warning("bus_snapshot_phone_dropped", length=len(raw))
        return None
    return phone


def clean_email(value: str | None) -> str | None:
    """Почта в нижнем регистре; не похожа на адрес или длиннее схемы — `None`."""
    email = (value or "").strip().lower()
    if not email:
        return None
    if len(email) > 255 or not _EMAIL.fullmatch(email):
        logger.warning("bus_snapshot_email_dropped", length=len(email))
        return None
    return email


def utc(moment: datetime) -> str:
    """Момент в RFC 3339 UTC (поле `date-time` схемы)."""
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def actor_of(actor: Actor) -> dict[str, Any]:
    """Кто изменил: сотрудник, бот или система (`Actor` схем CRM и identity)."""
    if actor.type == "user" and actor.user_id is not None:
        return {"type": "staff", "crm_user_id": actor.user_id}
    return {"type": "bot" if actor.type == "bot" else "system"}


async def fresh_updated_at(session: AsyncSession, model: Any, row_id: int) -> datetime:
    """`updated_at` строки в базе после `flush` (триггер ведёт его при каждом UPDATE)."""
    await session.flush()
    value = await session.scalar(select(model.updated_at).where(model.id == row_id))
    return value if value is not None else datetime.now(UTC)


async def db_now(session: AsyncSession) -> datetime:
    """Начало транзакции по часам базы: то же время, что триггер пишет в `updated_at`."""
    value = await session.scalar(select(func.now()))
    return value if value is not None else datetime.now(UTC)


async def user_ref(session: AsyncSession, user_id: int | None) -> dict[str, Any] | None:
    """Сотрудник-ответственный (`UserRef`); нет или удалён — `None`."""
    if user_id is None:
        return None
    name = await session.scalar(select(User.full_name).where(User.id == user_id))
    if name is None:
        return None
    return {"crm_user_id": user_id, "full_name": required_text(name, 255)}


async def client_snapshot(session: AsyncSession, client: Client) -> dict[str, Any]:
    return {
        "crm_client_id": client.id,
        "erp_company_id": client.erp_company_id,
        "name": required_text(client.name, 255),
        "inn": clip(client.inn, 32),
        "segment": clip(client.segment, 64),
        "is_active": bool(client.is_active),
        "owner": await user_ref(session, client.owner_user_id),
        "updated_at": utc(await fresh_updated_at(session, Client, client.id)),
    }


async def _telegram(
    session: AsyncSession, identity_id: int | None
) -> tuple[int | None, str | None, str | None]:
    """Telegram контакта: id, имя пользователя без @ и имя профиля (NOTIFY-1: кабинет показывает,
    какой аккаунт привязан)."""
    if identity_id is None:
        return None, None, None
    row = (
        await session.execute(
            select(
                TelegramIdentity.tg_user_id,
                TelegramIdentity.tg_username,
                TelegramIdentity.tg_first_name,
            ).where(TelegramIdentity.id == identity_id)
        )
    ).first()
    if row is None:
        return None, None, None
    return int(row[0]), clip((row[1] or "").lstrip("@"), 64), clip(row[2], 255)


async def contact_snapshot(session: AsyncSession, contact: ClientContact) -> dict[str, Any]:
    erp_company_id = await session.scalar(
        select(Client.erp_company_id).where(Client.id == contact.client_id)
    )
    telegram_user_id, telegram_username, telegram_name = await _telegram(
        session, contact.telegram_identity_id
    )
    snapshot: dict[str, Any] = {
        "crm_contact_id": contact.id,
        "crm_client_id": contact.client_id,
        "erp_company_id": erp_company_id,
        "full_name": required_text(contact.full_name, 255),
        "position": clip(contact.position, 255),
        "phone_e164": clean_phone(contact.phone_e164),
        "email": clean_email(contact.email),
        "telegram_user_id": telegram_user_id,
        "is_primary": bool(contact.is_primary),
        "updated_at": utc(await fresh_updated_at(session, ClientContact, contact.id)),
    }
    # Какой аккаунт привязан (NOTIFY-1): кабинет показывает контакту; без значения поле не шлём.
    if telegram_username:
        snapshot["telegram_username"] = telegram_username
    if telegram_name:
        snapshot["telegram_name"] = telegram_name
    if contact.preferred_channel:
        # Предпочитаемый канал (D1-9): ERP берёт его при приглашении в кабинет; без выбора поле не
        # шлём.
        snapshot["preferred_channel"] = contact.preferred_channel
    return snapshot


async def lead_snapshot(session: AsyncSession, lead: Lead) -> dict[str, Any]:
    """Лид без контактов и переписки: персональные данные лида в события не попадают."""
    return {
        "crm_lead_id": lead.id,
        "crm_client_id": lead.client_id,
        "display_name": (lead.display_name or "").strip()[:255],
        "company_name": clip(lead.company_name, 255),
        "stage": lead.stage if lead.stage in _LEAD_STAGES else "new",
        **_lead_source(lead.source),
        "language": lead.language if lead.language in _LANGUAGES else "ru",
        "score": min(100, max(0, int(lead.score or 0))),
        "assigned_user": await user_ref(session, lead.assigned_user_id),
        "erp_request_id": lead.erp_request_id,
        "updated_at": utc(await fresh_updated_at(session, Lead, lead.id)),
    }


def _lead_source(source: str | None) -> dict[str, Any]:
    """`source` по перечню v1 и, если точного значения в перечне нет, `source_detail` (CHAT-1)."""
    if source in _LEAD_SOURCES:
        return {"source": source}
    if source in _LEAD_SOURCE_DETAIL:
        return {"source": _LEAD_SOURCE_DETAIL[source], "source_detail": source}
    return {"source": "telegram"}


def role_code(role: PlatformRole) -> str | None:
    """Код роли Платформы для события (`ADMIN`, `MANAGER`, …); у ролей без кода — `None`."""
    code = (role.code or "").removeprefix(_TEMPLATE_PREFIX)
    return code if _ROLE_CODE.fullmatch(code) else None


def _grants(roles: Sequence[PlatformRole]) -> list[RoleGrant]:
    """Матрица системной роли — из каталога (она неизменна, ADR-0012 п. 2), прочих — данные роли."""
    return [
        RoleGrant(dict(ROLE_ACCESS[r.code]), (), r.code)
        if r.is_system and r.code in SYSTEM_ROLE_CODES
        else RoleGrant(dict(r.access), tuple(r.restricted_fields), r.code)
        for r in roles
    ]


def eds_permissions(roles: Sequence[PlatformRole], *, is_active: bool) -> list[str]:
    """Права EDS сотрудника из его ролей по каталогу (сортированный список); неактивный — пусто."""
    return list(eds_permissions_of(_grants(roles), is_active=is_active))


def catalog_sections(roles: Sequence[PlatformRole], *, is_active: bool) -> dict[str, str]:
    """Разделы каталога модулей EDS и ERP, которые дают сотруднику его роли: объединение матриц
    (максимум по разделу, порядок каталога); неактивный — пусто. Нужны EDS для зоны исполнителя
    резолюции (D1-8, B-007)."""
    if not is_active:
        return {}
    merged = merge_access(_grants(roles))
    return {
        key: level for key, level in merged.items() if key.startswith(PUBLISHED_SECTION_PREFIXES)
    }


async def position_names_of(session: AsyncSession, user: User) -> dict[str, str] | None:
    """Названия выбранной должности сотрудника из сохранённой копии справочника (ERP не ждём)."""
    if not user.position_code:
        return None
    found = find_position(user.position_code, await copy_in(session))
    return found.names() if found else None


def user_fields(
    user: User,
    roles: Sequence[PlatformRole],
    position_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Поля снимка сотрудника, зависящие от его данных и ролей (всё, кроме id и `updated_at`).

    Должность — выбранная из справочника на языке самого сотрудника (пустой перевод — русский),
    иначе прежняя строка.

    По двум таким срезам — до и после — считается `changed_fields` (`changed_user_fields`)."""
    codes = sorted({code for role in roles if (code := role_code(role))})
    access = sorted(set(user.platform_access or ["crm"]) & {"crm", "erp"})
    is_active = bool(user.is_active)
    return {
        "email": (user.email or "").strip().lower(),
        "full_name": required_text(user.full_name, 255),
        "position": clip(position_display(user.position, position_names, user.language), 120),
        "language": user.language if user.language in _LANGUAGES else "ru",
        "is_active": is_active,
        "platform_roles": codes,
        "systems": access,
        "erp_role_codes": sorted(set(user.erp_role_codes or [])),
        "permissions": {
            "eds": eds_permissions(roles, is_active=is_active),
            "sections": catalog_sections(roles, is_active=is_active),
        },
        "deputy": deputy_of(user),
    }


def deputy_of(user: User) -> dict[str, Any] | None:
    """Замещение на период (`user.deputy`, SIGN-2, ADR-0024 п. 2): заместитель получает задачи
    подписи отсутствующего, прав замещение не даёт. Нет периода — `None`; период без заместителя
    (его отключили) — `crm_user_id = null`."""
    if user.deputy_from is None or user.deputy_to is None:
        return None
    return {
        "crm_user_id": user.deputy_user_id,
        "date_from": user.deputy_from.isoformat(),
        "date_to": user.deputy_to.isoformat(),
    }


def changed_user_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Имена полей снимка, изменившихся между двумя срезами `user_fields`."""
    return sorted(name for name in after if before.get(name) != after[name])


async def user_snapshot(session: AsyncSession, user: User) -> dict[str, Any]:
    """Сотрудник без пароля, токенов, Telegram и журнала входов (идентичность v1 живёт в CRM).

    `permissions.eds` — права EDS из ролей (ADR-0012 п. 5, sso-token.md): подписчик заменяет их
    целиком; пустой список — доступа к EDS нет.
    """
    roles = await platform_roles_repo.sets_of_user(session, user.id)
    return {
        "crm_user_id": user.id,
        **user_fields(user, roles, await position_names_of(session, user)),
        "updated_at": utc(await fresh_updated_at(session, User, user.id)),
    }
