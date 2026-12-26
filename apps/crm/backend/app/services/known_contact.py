"""Сообщение известного контакта компании — не новый лид (КОНТР-1а).

Компания прикрепляется к лиду только по признакам, которые проверила сама система (SEC-CRM-4):

* CHECKED — Telegram, уже привязанный к контакту или компании, и номер, который этому аккаунту
  дал сам Telegram (кнопка «Поделиться номером»). Действие сотрудника — тоже проверка, оно
  прикрепляет компанию своим путём (`services/clients._bind_identities`);
* CLAIMED — всё, что набрано: телефон и почта лида (форма сайта, переписка).

По CHECKED лид получает компанию, ответственного за неё и уходит из «Новых». По CLAIMED лид тоже
уходит ответственному за компанию (один человек узнаёт сразу), но компания НЕ прикрепляется:
остаётся пометка «называет себя контактом компании — не подтверждено», и подтверждает её сотрудник.
Нет ответственного — лид идёт в обычную очередь с той же пометкой. Ничего не удаляется, кто и когда
переназначил — в аудите (`lead.known_contact`).

Контакт компании A никогда не привязывается к компании B: нескольких кандидатов и конфликта с
уже выбранной компанией лида правило не разрешает — лид остаётся как есть. Лид, который уже
ведёт человек, не трогается.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import structlog
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bus import events as bus_events
from app.domain.company_conversation import CLAIM_KEY, MARK_KEY
from app.domain.stages import Stage
from app.models.auth import User
from app.models.clients import Client, ClientContact
from app.models.leads import Lead, TelegramIdentity
from app.models.qualification import StageTransition
from app.repositories import events
from app.security import audit
from app.security.audit import Actor

logger = structlog.get_logger(__name__)

__all__ = ["Outcome", "apply", "company_of_lead"]

# Стадии, в которых лид ещё не в работе у человека: правило применимо только к ним.
_OPEN_STAGES = (Stage.NEW, Stage.ENGAGED, Stage.QUALIFIED, Stage.UNRESPONSIVE)


class Outcome(StrEnum):
    NONE = "none"  # не известный контакт, неоднозначно или лид уже в работе
    MARKED = "marked"  # компания проставлена, ответственного за неё нет
    CLAIMED = "claimed"  # только набранные данные: пометка «не подтверждено», компании нет
    ASSIGNED = "assigned"  # компания и ответственный
    UNCHANGED = "unchanged"  # правило уже применено


class Proof(StrEnum):
    CHECKED = "checked"  # the system verified it itself
    CLAIMED = "claimed"  # typed by the person, proves nothing


@dataclass(frozen=True, slots=True)
class _Evidence:
    identity_ids: list[int]
    phones: set[str]
    emails: set[str]


async def _evidence(session: AsyncSession, lead: Lead) -> dict[Proof, _Evidence]:
    """The one place that says what about a lead is verified and what is only typed."""
    rows = (
        await session.execute(
            select(TelegramIdentity.id, TelegramIdentity.phone_e164).where(
                TelegramIdentity.lead_id == lead.id
            )
        )
    ).all()
    given = {p for _, p in rows if p}  # shared through Telegram: the sender's own number
    typed_phones = {lead.phone_e164} - given if lead.phone_e164 else set()
    typed_emails = {lead.email.lower()} if lead.email else set()
    return {
        Proof.CHECKED: _Evidence([int(i) for i, _ in rows], given, set()),
        Proof.CLAIMED: _Evidence([], typed_phones, typed_emails),
    }


def _contact_match(ev: _Evidence) -> list[ColumnElement[bool]]:
    match: list[ColumnElement[bool]] = []
    if ev.identity_ids:
        match.append(ClientContact.telegram_identity_id.in_(ev.identity_ids))
    if ev.phones:
        match.append(ClientContact.phone_e164.in_(ev.phones))
    if ev.emails:
        match.append(func.lower(ClientContact.email).in_(ev.emails))
    return match


async def _candidates(session: AsyncSession, ev: _Evidence) -> set[int]:
    """Активные компании, на контакт которых указывают признаки."""
    match = _contact_match(ev)
    found: set[int] = set()
    if match:
        stmt = (
            select(ClientContact.client_id)
            .join(Client, Client.id == ClientContact.client_id)
            .where(or_(*match), Client.is_active.is_(True))
        )
        found |= {int(i) for i in (await session.scalars(stmt)).all()}
    if ev.identity_ids:
        linked = (
            select(TelegramIdentity.client_id)
            .join(Client, Client.id == TelegramIdentity.client_id)
            .where(TelegramIdentity.id.in_(ev.identity_ids), Client.is_active.is_(True))
        )
        found |= {int(i) for i in (await session.scalars(linked)).all() if i is not None}
    return found


async def _active_client(session: AsyncSession, client_id: int | None) -> Client | None:
    client = await session.get(Client, client_id) if client_id is not None else None
    return client if client is not None and client.is_active else None


async def company_of_lead(session: AsyncSession, lead: Lead) -> Client | None:
    """Компания, к которой лид относится однозначно и проверенно; иначе `None`."""
    found = await _candidates(session, (await _evidence(session, lead))[Proof.CHECKED])
    if lead.client_id is not None:
        chosen = lead.client_id if (not found or lead.client_id in found) else None
    else:
        chosen = next(iter(found)) if len(found) == 1 else None
    return await _active_client(session, chosen)


def _applicable(lead: Lead) -> bool:
    if (
        lead.erased_at is not None
        or lead.discarded_kind is not None
        or lead.owner_mode == "human"
        or lead.stage not in _OPEN_STAGES
    ):
        return False
    if lead.assigned_user_id is None:
        return True
    facts = lead.qualification or {}
    mark = facts.get(MARK_KEY) or facts.get(CLAIM_KEY)
    # Переназначенный человеком после метки лид правило не трогает.
    return isinstance(mark, dict) and mark.get("user_id") == lead.assigned_user_id


async def _matched_contact(session: AsyncSession, lead: Lead, client_id: int) -> int | None:
    """Контакт компании, опознанный по проверенным признакам; неоднозначно — `None`."""
    match = _contact_match((await _evidence(session, lead))[Proof.CHECKED])
    if not match:
        return None
    ids = (
        await session.scalars(
            select(ClientContact.id).where(ClientContact.client_id == client_id, or_(*match))
        )
    ).all()
    return int(ids[0]) if len(ids) == 1 else None


async def _owner_of(session: AsyncSession, client: Client) -> User | None:
    owner = await session.get(User, client.owner_user_id) if client.owner_user_id else None
    return owner if owner is not None and owner.is_active and not owner.is_service else None


def _hand_to(session: AsyncSession, lead: Lead, owner: User, reason: str) -> None:
    """Лид уходит ответственному за компанию и из «Новых»."""
    lead.assigned_user_id = owner.id
    if lead.owner_mode == "paused":  # запрос с сайта: бота в чате нет, ведёт ответственный
        lead.owner_mode = "human"
    if lead.stage != Stage.NEW:
        return
    stage_from = lead.stage
    lead.stage = Stage.ENGAGED.value
    session.add(
        StageTransition(
            lead_id=lead.id,
            from_stage=stage_from,
            to_stage=lead.stage,
            source="system",
            actor_user_id=None,
            reason=reason,
        )
    )


async def apply(session: AsyncSession, lead: Lead, actor: Actor | None = None) -> Outcome:
    """Применяет правило к лиду в транзакции вызывающего. Уведомлений человеку снаружи нет."""
    who = actor or Actor.system()
    if not _applicable(lead):
        return Outcome.NONE
    client = await company_of_lead(session, lead)
    if client is None:
        return await _claim(session, lead, who)
    before = _view(lead)
    if lead.client_id is None:
        lead.client_id = client.id
    if not lead.company_name:
        lead.company_name = client.name
    owner = await _owner_of(session, client)
    if owner is None:
        return await _finish(session, lead, who, before, Outcome.MARKED, ())
    if MARK_KEY in (lead.qualification or {}) and lead.assigned_user_id == owner.id:
        return Outcome.UNCHANGED
    _hand_to(session, lead, owner, "known company contact")
    lead.qualification = {
        **(lead.qualification or {}),
        MARK_KEY: {
            "client_id": client.id,
            "user_id": owner.id,
            "contact_id": await _matched_contact(session, lead, client.id),
            "at": datetime.now(UTC).isoformat(),
        },
    }
    return await _finish(session, lead, who, before, Outcome.ASSIGNED, ("assigned_user", "client"))


async def _claim(session: AsyncSession, lead: Lead, who: Actor) -> Outcome:
    """Набранные данные — только подсказка: маршрут ответственному и пометка, без компании."""
    evidence = await _evidence(session, lead)
    if lead.client_id is not None or await _candidates(session, evidence[Proof.CHECKED]):
        return Outcome.NONE  # конфликт или неоднозначность проверенных признаков
    found = await _candidates(session, evidence[Proof.CLAIMED])
    client = await _active_client(session, next(iter(found)) if len(found) == 1 else None)
    if client is None:
        return Outcome.NONE
    owner = await _owner_of(session, client)
    owner_id = owner.id if owner is not None else None
    previous = (lead.qualification or {}).get(CLAIM_KEY) or {}
    if (previous.get("client_id"), previous.get("user_id")) == (client.id, owner_id):
        return Outcome.UNCHANGED
    before = _view(lead)
    if owner is not None:
        _hand_to(session, lead, owner, "claimed company contact")
    lead.qualification = {
        **(lead.qualification or {}),
        CLAIM_KEY: {
            "client_id": client.id,
            "name": client.name,
            "user_id": owner_id,
            "at": datetime.now(UTC).isoformat(),
        },
    }
    changed = ("assigned_user",) if owner is not None else ()
    return await _finish(
        session, lead, who, before, Outcome.CLAIMED, changed, {"claimed_client_id": client.id}
    )


def _view(lead: Lead) -> dict[str, Any]:
    return {
        "stage": lead.stage,
        "owner_mode": lead.owner_mode,
        "assigned_user_id": lead.assigned_user_id,
        "client_id": lead.client_id,
    }


async def _finish(
    session: AsyncSession,
    lead: Lead,
    who: Actor,
    before: dict[str, Any],
    outcome: Outcome,
    changed: tuple[str, ...],
    extra: dict[str, Any] | None = None,
) -> Outcome:
    after = {**_view(lead), **(extra or {})}
    if after == before:
        return Outcome.UNCHANGED
    await audit.record(
        session, who, "lead.known_contact", "lead", lead.id, before=before, after=after
    )
    await events.publish(session, "lead.updated", lead_id=lead.id, owner_mode=lead.owner_mode)
    if changed:
        await bus_events.lead_updated(session, lead, who, changed)
        if before["stage"] != after["stage"]:
            await bus_events.lead_stage_changed(
                session,
                lead,
                from_stage=before["stage"],
                to_stage=after["stage"],
                actor=who,
                source="system",
                reason="claimed company contact" if extra else "known company contact",
            )
    logger.info("lead_known_contact", lead_id=lead.id, outcome=outcome.value)
    return outcome
