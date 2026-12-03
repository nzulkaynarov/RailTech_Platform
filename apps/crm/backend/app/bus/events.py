"""Публикация событий CRM на шину из сервисного слоя (CONTRACTS §9, правило кода «события только
через rt_bus»).

Каждая функция вызывается внутри транзакции изменения (`async with session.begin()`): строка outbox
пишется той же транзакцией, откат изменения откатывает и событие. Вне транзакции шина бросает
`NotInTransactionError`; ошибка схемы (`EventValidationError`) тоже не глотается — изменение
откатывается, а не уходит без события. Данные — снимок сущности (`app.bus.snapshots`), телефоны и
почта нормализованы до публикации.

Типы: `uz.railtech.crm.{client,contact,lead}.*.v1`, `uz.railtech.identity.user.*.v1`,
`uz.railtech.crm.mail.{sent,failed}.v1` — итог письма, запрошенного ERP или EDS (W18A-P1),
`uz.railtech.crm.ai_policy.changed.v1` — политика защиты данных для ИИ (PD-BIZ, проекция EDS).
Сообщение переписки (`lead.message_added`, D1-1) — сигнал без текста: подписчик (BFF
Платформы) перезапрашивает переписку API CRM. Ответ менеджера в чат кабинета
(`cabinet.message_sent`, CHAT-1, ADR-0023) — с текстом: ERP показывает его в ленте кабинета.
"""

import re
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from rt_bus.errors import NotInTransactionError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus import snapshots
from app.bus.reasons import reason_code
from app.bus.runtime import get_bus
from app.models.auth import User
from app.models.clients import Client, ClientContact
from app.models.email import EmailLog
from app.models.leads import Lead, Message
from app.security.audit import Actor

CLIENT_CREATED = "uz.railtech.crm.client.created.v1"
CLIENT_UPDATED = "uz.railtech.crm.client.updated.v1"
CONTACT_CREATED = "uz.railtech.crm.contact.created.v1"
CONTACT_UPDATED = "uz.railtech.crm.contact.updated.v1"
CONTACT_DELETED = "uz.railtech.crm.contact.deleted.v1"
LEAD_CREATED = "uz.railtech.crm.lead.created.v1"
LEAD_UPDATED = "uz.railtech.crm.lead.updated.v1"
LEAD_ERASED = "uz.railtech.crm.lead.erased.v1"
LEAD_MERGED = "uz.railtech.crm.lead.merged.v1"
LEAD_MESSAGE_ADDED = "uz.railtech.crm.lead.message_added.v1"
LEAD_STAGE_CHANGED = "uz.railtech.crm.lead.stage_changed.v1"
USER_CREATED = "uz.railtech.identity.user.created.v1"
USER_UPDATED = "uz.railtech.identity.user.updated.v1"
USER_DEACTIVATED = "uz.railtech.identity.user.deactivated.v1"
MAIL_SENT = "uz.railtech.crm.mail.sent.v1"
MAIL_FAILED = "uz.railtech.crm.mail.failed.v1"
AI_POLICY_CHANGED = "uz.railtech.crm.ai_policy.changed.v1"
COMPANY_PROFILE_CHANGED = "uz.railtech.crm.company_profile.changed.v1"
BOT_CHANGED = "uz.railtech.crm.bot.changed.v1"
PARTNER_CLIENT_RESOLVED = "uz.railtech.crm.partner.client_resolved.v1"
CABINET_MESSAGE_SENT = "uz.railtech.crm.cabinet.message_sent.v1"
IMPORT_SUBMITTED = "uz.railtech.crm.import.submitted.v1"


def _require_transaction(session: AsyncSession) -> None:
    """Событие — только внутри транзакции изменения. Проверка первой: построение снимка уже
    читает базу и само открыло бы транзакцию (autobegin), после чего проверка шины ничего не видит.
    """
    if not session.in_transaction():
        raise NotInTransactionError(
            "a bus event needs the transaction of the change: use `async with session.begin()`"
        )


def _internal(lead: Lead) -> bool:
    """Диалоги песочницы (тест бота админом) — не данные клиентов: на шину не уходят."""
    return lead.source == "sandbox"


def _changed(fields: Iterable[str]) -> dict[str, Any]:
    names = sorted(set(fields))
    return {"changed_fields": names} if names else {}


async def _publish(
    session: AsyncSession, event_type: str, data: dict[str, Any], subject: str
) -> None:
    await get_bus().publish(session, event_type, data, subject=subject)


async def client_created(session: AsyncSession, client: Client, actor: Actor) -> None:
    _require_transaction(session)
    data = {"client": await snapshots.client_snapshot(session, client)}
    data["actor"] = snapshots.actor_of(actor)
    await _publish(session, CLIENT_CREATED, data, f"client/{client.id}")


async def client_updated(
    session: AsyncSession, client: Client, actor: Actor, changed: Iterable[str] = ()
) -> None:
    _require_transaction(session)
    data = {
        "client": await snapshots.client_snapshot(session, client),
        **_changed(changed),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, CLIENT_UPDATED, data, f"client/{client.id}")


async def partner_client_resolved(
    session: AsyncSession,
    *,
    erp_company_id: int,
    status: str,
    crm_client_id: int,
    matched_by: str | None = None,
    contacts: list[dict[str, int]] | None = None,
    conflict_erp_company_id: int | None = None,
) -> None:
    """Итог запроса ERP «завести клиента для партнёра» (PART-CRM): `linked` или `conflict`.

    Только идентификаторы.
    """
    _require_transaction(session)
    data: dict[str, Any] = {
        "erp_company_id": erp_company_id,
        "status": status,
        "crm_client_id": crm_client_id,
        "actor": snapshots.actor_of(Actor.system()),
    }
    if matched_by is not None:
        data["matched_by"] = matched_by
    if contacts is not None:
        data["contacts"] = contacts
    if status == "conflict":
        data["conflict_erp_company_id"] = conflict_erp_company_id
    await _publish(session, PARTNER_CLIENT_RESOLVED, data, f"client/{crm_client_id}")


async def contact_created(session: AsyncSession, contact: ClientContact, actor: Actor) -> None:
    _require_transaction(session)
    data = {
        "contact": await snapshots.contact_snapshot(session, contact),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, CONTACT_CREATED, data, f"contact/{contact.id}")


async def contact_updated(session: AsyncSession, contact: ClientContact, actor: Actor) -> None:
    _require_transaction(session)
    data = {
        "contact": await snapshots.contact_snapshot(session, contact),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, CONTACT_UPDATED, data, f"contact/{contact.id}")


async def contact_deleted(
    session: AsyncSession,
    *,
    contact_id: int,
    client_id: int,
    erp_company_id: int | None,
    actor: Actor,
) -> None:
    """`deleted_at` — время базы (начало транзакции), как `updated_at` снимков: подписчик сравнивает
    их между собой, и часы приложения с часами базы смешивать нельзя.
    """
    _require_transaction(session)
    deleted_at = await snapshots.db_now(session)
    data = {
        "crm_contact_id": contact_id,
        "crm_client_id": client_id,
        "erp_company_id": erp_company_id,
        "deleted_at": snapshots.utc(deleted_at),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, CONTACT_DELETED, data, f"contact/{contact_id}")


async def lead_created(session: AsyncSession, lead: Lead, actor: Actor) -> None:
    _require_transaction(session)
    if _internal(lead):
        return
    data = {
        "lead": await snapshots.lead_snapshot(session, lead),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, LEAD_CREATED, data, f"lead/{lead.id}")


async def lead_updated(
    session: AsyncSession, lead: Lead, actor: Actor, changed: Iterable[str] = ()
) -> None:
    _require_transaction(session)
    if _internal(lead):
        return
    data = {
        "lead": await snapshots.lead_snapshot(session, lead),
        **_changed(changed),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, LEAD_UPDATED, data, f"lead/{lead.id}")


async def lead_stage_changed(
    session: AsyncSession,
    lead: Lead,
    *,
    from_stage: str,
    to_stage: str,
    actor: Actor,
    source: str = "",
    reason: str | None = None,
) -> None:
    _require_transaction(session)
    if _internal(lead):
        return
    data: dict[str, Any] = {
        "lead": await snapshots.lead_snapshot(session, lead),
        "from": from_stage,
        "to": to_stage,
    }
    text = reason_code(source, reason)
    if text is not None:
        data["reason"] = text
    data["actor"] = snapshots.actor_of(actor)
    await _publish(session, LEAD_STAGE_CHANGED, data, f"lead/{lead.id}")


async def lead_erased(
    session: AsyncSession, lead: Lead, actor: Actor, *, cabinet: dict[str, Any] | None = None
) -> None:
    """Лид обезличен по запросу: только идентификаторы и время; подписчики стирают свои копии.

    `cabinet` — чьи сообщения ленты кабинета стереть (CHAT-1): `erp_company_id`, `scope`
    (`authors` — только этих авторов, `company` — вся лента), `erp_contact_ids`."""
    _require_transaction(session)
    if _internal(lead):
        return
    data: dict[str, Any] = {
        "crm_lead_id": lead.id,
        "crm_client_id": lead.client_id,
        "erased_at": snapshots.utc(await snapshots.db_now(session)),
        "actor": snapshots.actor_of(actor),
    }
    if cabinet is not None:
        data["cabinet"] = cabinet
    await _publish(session, LEAD_ERASED, data, f"lead/{lead.id}")


async def lead_merged(
    session: AsyncSession, survivor: Lead, merged_lead_id: int, actor: Actor
) -> None:
    """Два лида склеены: снимок выжившего и id поглощённого (его больше нет в CRM)."""
    _require_transaction(session)
    if _internal(survivor):
        return
    data = {
        "lead": await snapshots.lead_snapshot(session, survivor),
        "merged_lead_id": merged_lead_id,
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, LEAD_MERGED, data, f"lead/{survivor.id}")


async def lead_message_added(
    session: AsyncSession,
    lead: Lead,
    message: Message,
    *,
    channel: str,
    sent_at: datetime,
    actor: Actor,
) -> None:
    """В переписке лида новое сообщение (входящее или исходящее). Только идентификаторы и
    признаки: текста, вложений и контактов в событии нет (D1-1, подсказка SSE «messages»)."""
    _require_transaction(session)
    if _internal(lead):
        return
    data = {
        "crm_lead_id": lead.id,
        "crm_client_id": lead.client_id,
        "message_id": message.id,
        "direction": "in" if message.role == "lead" else "out",
        "author": message.role,
        "channel": channel,
        "has_attachments": bool(message.attachments),
        "handoff": lead.owner_mode != "bot",
        "crm_assigned_user_id": lead.assigned_user_id,
        "sent_at": snapshots.utc(sent_at),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, LEAD_MESSAGE_ADDED, data, f"lead/{lead.id}")


async def cabinet_message_sent(
    session: AsyncSession,
    lead: Lead,
    message: Message,
    *,
    erp_company_id: int,
    crm_client_id: int | None,
    manager_name: str | None,
    actor: Actor,
) -> None:
    """Ответ менеджера в чат кабинета (CHAT-1): ERP кладёт его в ленту компании; та же
    транзакция, что и строка сообщения."""
    _require_transaction(session)
    await session.refresh(message, attribute_names=["created_at"])
    data = {
        "message_id": message.id,
        "crm_lead_id": lead.id,
        "crm_client_id": crm_client_id,
        "erp_company_id": erp_company_id,
        "text": message.text,
        "manager_name": (manager_name or "").strip()[:255] or None,
        "sent_at": snapshots.utc(message.created_at),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, CABINET_MESSAGE_SENT, data, f"lead/{lead.id}")


async def user_created(session: AsyncSession, user: User, actor: Actor) -> None:
    _require_transaction(session)
    data = {
        "user": await snapshots.user_snapshot(session, user),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, USER_CREATED, data, f"user/{user.id}")


async def user_updated(
    session: AsyncSession, user: User, actor: Actor, changed: Iterable[str] = ()
) -> None:
    _require_transaction(session)
    data = {
        "user": await snapshots.user_snapshot(session, user),
        **_changed(changed),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, USER_UPDATED, data, f"user/{user.id}")


async def user_deactivated(
    session: AsyncSession, user_id: int, actor: Actor, reason: str | None = None
) -> None:
    _require_transaction(session)
    data: dict[str, Any] = {"crm_user_id": user_id}
    text = snapshots.clip(reason, 500)
    if text is not None:
        data["reason"] = text
    data["actor"] = snapshots.actor_of(actor)
    await _publish(session, USER_DEACTIVATED, data, f"user/{user_id}")


async def mail_result(
    session: AsyncSession, row: EmailLog, *, bounce_reason: str | None = None
) -> None:
    """Итог письма другой системы (W18A-P1): `sent` или `failed` — в транзакции смены статуса.

    Только для запросов по шине с `notify`; свои письма CRM итогов не публикуют. Ни текста, ни
    адресов — ключ запроса, назначение и объект отправителя. `bounce_reason` — отчёт о недоставке
    пришёл уже после «отправлено» (почта приняла и вернула): итог `failed` с кодом причины отчёта,
    отправитель узнаёт, что письмо до адресата не дошло.
    """
    if row.source == "crm" or not row.notify or row.request_key is None:
        return
    _require_transaction(session)
    data: dict[str, Any] = {
        "requester": row.source,
        "request_key": row.request_key,
        "purpose": row.purpose or row.template,
        "email_log_id": row.id,
        "attempts": row.attempts,
    }
    if row.ref_kind and row.ref_id:
        data["ref"] = {"kind": row.ref_kind, "id": row.ref_id}
    if row.status == "sent" and bounce_reason is None:
        data["sent_at"] = snapshots.utc(row.sent_at or datetime.now(UTC))
        event_type = MAIL_SENT
    else:
        reason, _, detail = (bounce_reason or row.error or "failed").partition(":")
        data["failed_at"] = snapshots.utc(datetime.now(UTC))
        data["reason"] = _reason_code(reason)
        detail = _ADDRESS.sub("<адрес>", detail).strip()
        if detail:
            data["detail"] = detail[:500]
        event_type = MAIL_FAILED
    await _publish(session, event_type, data, f"email_log/{row.id}")


async def ai_policy_changed(
    session: AsyncSession, policy: str, actor: Actor, changed_at: datetime | None = None
) -> None:
    """Политика защиты данных для ИИ сохранена (PD-BIZ): снимок для EDS, в той же транзакции.

    `changed_at` — для повторной публикации (время сохранения); по умолчанию — время базы."""
    _require_transaction(session)
    data = {
        "pii_policy": policy,
        "changed_at": snapshots.utc(changed_at or await snapshots.db_now(session)),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, AI_POLICY_CHANGED, data, "ai_policy/pii")


async def company_profile_changed(
    session: AsyncSession, company: dict[str, Any], actor: Actor, changed_at: datetime | None = None
) -> None:
    """Раздел «Компания» сохранён (задача «Н3a2», FIX-42): название и контакты — снимок
    для ERP (письма, документы, кабинет), в той же транзакции. `changed_at` — для повторной
    публикации (время сохранения)."""
    _require_transaction(session)
    data = {
        "name": str(company.get("name") or "").strip()[:255],
        "phone": str(company.get("phone") or "").strip()[:100],
        "site": str(company.get("site") or "").strip()[:200],
        "address": str(company.get("address") or "").strip()[:300],
        "changed_at": snapshots.utc(changed_at or await snapshots.db_now(session)),
        "actor": snapshots.actor_of(actor),
    }
    await _publish(session, COMPANY_PROFILE_CHANGED, data, "company_profile")


async def bot_changed(session: AsyncSession, username: str, changed_at: datetime) -> None:
    """Процесс бота узнал своё имя в Telegram (`getMe`): CRM — единственный источник имени
    бота ансамбля; ERP держит проекцию для ссылки привязки и кабинета. В той же транзакции,
    что запись состояния бота."""
    _require_transaction(session)
    data = {
        "username": username.lstrip("@")[:32],
        "changed_at": snapshots.utc(changed_at),
        "actor": snapshots.actor_of(Actor.system()),
    }
    await _publish(session, BOT_CHANGED, data, "bot")


_ADDRESS = re.compile(r"[^\s,:;<>]+@[^\s,:;<>]+")


def _reason_code(reason: str) -> str:
    code = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in reason.strip().lower())
    return (code if code[:1].isalpha() else "failed")[:64]


async def import_submitted(
    session: AsyncSession,
    *,
    import_id: uuid.UUID,
    mail_id: int,
    message_id: str,
    author_user_id: int,
    type_hint: str,
    attachments: list[dict[str, object]],
) -> None:
    """Письмо передано в единый импорт действием сотрудника (ИМП-4, ADR-0034 §4 п. 5, L2).

    Текста письма нет — EDS читает его по публичному API CRM (служебный токен); есть опись вложений
    (`index`, `name`, `content_type`, `size`, `sha256`), по ней EDS сверяет полученные байты.
    """
    _require_transaction(session)
    data = {
        "import_id": str(import_id),
        "mail": {"id": mail_id, "message_id": message_id[:500]},
        "attachments": attachments,
        "type_hint": type_hint,
        "author": {"kind": "employee", "ref": author_user_id},
    }
    await _publish(session, IMPORT_SUBMITTED, data, f"import/{import_id}")
