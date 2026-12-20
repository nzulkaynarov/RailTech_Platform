"""Кнопка «Забрать» в канале команды (SPEC §9.1): те же правила, что «Забрать» в CRM.

Кнопка несёт id передачи (`take:e<id>`): нажатие на устаревшую карточку (передача уже
забрана/закрыта, или старая кнопка `take:<id лида>`) отвечает «Карточка устарела» и обновляет
пост. Кто может забрать лида, решает `LeadService.take` (одно правило, `decide()`): отказ несёт
имена тех, кто лида ведёт или может им распорядиться (`who_can`).
"""

import structlog
from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import DomainError
from app.models.qualification import Escalation
from app.repositories import platform_roles as platform_roles_repo
from app.repositories import users as users_repo
from app.security.principal import Principal
from app.security.rbac import Rbac
from app.services import channel_texts as tx
from app.services.channel_card import TAKE_PREFIX, parse_take
from app.services.leads import LeadService

logger = structlog.get_logger(__name__)
router = Router(name="team-channel")
TAKEABLE = ("open", "snoozed")


@router.callback_query(F.data.startswith(TAKE_PREFIX))
async def on_take(
    query: CallbackQuery,
    sessions: async_sessionmaker[AsyncSession],
    leads: LeadService,
    rbac: Rbac,
) -> None:
    parsed = parse_take(query.data or "")
    if parsed is None:
        await query.answer()
        return
    async with sessions() as session:
        escalation = await _escalation(session, *parsed)
        user = await users_repo.by_tg_user_id(session, query.from_user.id)
        roles = await users_repo.roles_of(session, user.id) if user else []
        role_ids = await platform_roles_repo.rbac_identity(session, user.id) if user else ()
    if escalation is None or parsed[0] == "lead" or escalation.status not in TAKEABLE:
        await query.answer(tx.STALE_CARD, show_alert=True)
        if escalation is not None:
            await _resync(escalation.id)
        return
    if user is None:
        await query.answer(tx.NOT_LINKED.format(tg_id=query.from_user.id), show_alert=True)
        return
    principal = Principal(
        user.id,
        user.full_name,
        tuple(roles),
        user.must_change_password,
        platform_role_ids=role_ids,
    )
    if principal.must_change_password:
        await query.answer(tx.TEMPORARY_CREDENTIALS_HINT, show_alert=True)
        return
    if not rbac.allowed(principal.rbac_roles, "leads", "take", principal.platform_role_ids):
        await query.answer(tx.NO_RIGHTS, show_alert=True)
        return
    try:
        await leads.take(principal, escalation.lead_id)
    except DomainError as exc:
        logger.info("channel_take_rejected", lead_id=escalation.lead_id, code=exc.code)
        await query.answer(_rejected(exc), show_alert=True)
        return
    await query.answer(tx.TAKEN)


async def _escalation(session: AsyncSession, kind: str, ident: int) -> Escalation | None:
    if kind == "escalation":
        return await session.get(Escalation, ident)
    # Старая кнопка с id лида: его открытая передача (чтобы обновить карточку).
    stmt = (
        select(Escalation)
        .where(Escalation.lead_id == ident, Escalation.status.in_(TAKEABLE))
        .order_by(Escalation.id.desc())
        .limit(1)
    )
    return (await session.scalars(stmt)).first()


async def _resync(escalation_id: int) -> None:
    from app.tasks.notify import enqueue_escalation

    try:
        await enqueue_escalation(escalation_id, new=False)
    except Exception as exc:  # noqa: BLE001 — очередь недоступна; карточку обновит следующий sync
        logger.warning("channel_resync_failed", escalation_id=escalation_id, error=repr(exc))


def _rejected(exc: DomainError) -> str:
    """Почему «Забрать» не сработало; неизвестная ошибка — не «нет прав», а «откройте CRM»."""
    name = exc.details.get("assigned_user_name")
    if exc.details.get("reason") == "not_lead_owner" or exc.details.get("who_can"):
        # as in the card: «ведёт» is the owner only, the others who may act are a separate line
        people = exc.details.get("who_can")
        names = [
            str(p["name"])
            for p in (people if isinstance(people, list) else [])
            if isinstance(p, dict) and p.get("name") and p.get("name") != name
        ][:2]
        parts = []
        if isinstance(name, str) and name:
            parts.append(tx.HELD_BY_OTHER.format(name=name))
            if names:
                parts.append(tx.HELD_WHO_CAN.format(names=", ".join(names)))
        elif names:
            parts.append(tx.HELD_FREE_WHO_CAN.format(names=", ".join(names)))
        if parts:
            return " ".join([*parts, tx.HELD_HINT])
    if exc.details.get("reason") == "lead_taken" and isinstance(name, str) and name:
        return tx.TAKEN_BY_OTHER.format(name=name)
    return tx.REJECTED.get(exc.code, tx.TAKE_FAILED)
