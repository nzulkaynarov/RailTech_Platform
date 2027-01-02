"""Deep-link `/start` бота: метка источника, заявка кабинета, подписанная ссылка на запрос с сайта
(D1-9).

Раньше параметр после `/start` терялся: `/start web` и `/start deal_<id>` здоровались как с чужим.
Разбор —
`domain/start_link.py`; здесь применение после того, как `ConversationService.start` завёл лида и
ответил:

* `web` — новый лид получает источник `web` («пришёл с сайта»); у существующего ничего не меняется;
* любой другой безопасный параметр — метка источника нового лида (`domain/lead_origin.py`,
  SPEC «Откуда пришёл лид»);
* `deal_<id>` — привязка к заявке только если этот Telegram уже привязан и проверен как клиент и
  заявка принадлежит
  именно этому клиенту; иначе — обычное приветствие и запись в аудит (чужую заявку подставить
  нельзя: ссылку
  кабинета может написать кто угодно);
* `lead_<…>` — подписанная ссылка из письма-подтверждения, выданная системой: Telegram-карточка
  склеивается с
  запросом с сайта (одноразово: если у запроса уже есть Telegram, ссылка не срабатывает);
* `tg_<…>` — ссылка привязки Telegram контактом из кабинета (NOTIFY-1):
  `ContactTelegramService.bind`.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain import client_texts
from app.domain.lead_origin import origin_from_start_payload
from app.domain.phone_asks import LINK_ENTRY_KEY
from app.domain.stages import OwnerMode, can_give_to_bot
from app.domain.start_link import StartLink, parse_start_payload, verify_lead_link
from app.models.deals import Deal
from app.models.leads import Conversation, Lead, LeadNote, TelegramIdentity
from app.repositories import events
from app.repositories import leads as repo
from app.repositories.lead_intake import CLOSED_STAGES, has_open_escalation
from app.security import audit
from app.services import lead_parts, message_log
from app.services.lead_merge import merge_with_lead

if TYPE_CHECKING:
    from app.services.contact_telegram import ContactTelegramService

logger = structlog.get_logger(__name__)

__all__ = ["StartLinkResult", "StartLinkService"]


@dataclass(frozen=True, slots=True)
class StartLinkResult:
    """Дополнительные сообщения бота после приветствия (на языке лида)."""

    texts: list[str] = field(default_factory=list)
    # The request went to the bot: the handler asks the dialog to answer it (WEB-LEAD-TG-BOT).
    answer_saved_request: bool = False
    # The signed link of a request was valid and this chat is now the request's chat (CHAN-3): the
    # handler answers at once, without the greeting, the language picker or the consent question.
    bound: bool = False


class StartLinkService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        key: bytes,
        contacts: "ContactTelegramService | None" = None,
    ) -> None:
        self._sessions = sessions
        self._key = key
        self._contacts = contacts

    async def apply(
        self,
        tg_user_id: int,
        payload: str | None,
        now: datetime | None = None,
        language_code: str | None = None,
    ) -> StartLinkResult:
        link = parse_start_payload(payload)
        if link.kind == "none":
            return StartLinkResult()
        if link.kind == "unknown":
            await self._origin(tg_user_id, payload, language_code)
            return StartLinkResult()
        moment = now or datetime.now(UTC)
        if link.kind == "contact":
            # Привязка Telegram контактом из кабинета (NOTIFY-1): своя транзакция и свой ответ.
            if self._contacts is None:
                return StartLinkResult()
            return StartLinkResult(await self._contacts.bind(tg_user_id, link.raw or "", moment))
        async with self._sessions() as session, session.begin():
            identity = await repo.get_identity(session, tg_user_id)
            if identity is None or identity.lead_id is None:
                return StartLinkResult()
            lead = await repo.get_lead(session, identity.lead_id, for_update=True)
            if lead is None or lead.erased_at is not None:
                return StartLinkResult()
            if link.kind == "web":
                self._write_origin(lead, payload, language_code)
                return await self._web(session, lead)
            if link.kind == "deal":
                return await self._deal(session, lead, identity, link)
            return await self._lead(session, lead, identity, link, moment)

    @staticmethod
    def _write_origin(lead: Lead, payload: str | None, language_code: str | None) -> bool:
        """Origin facts of a brand-new lead (no history, no facts yet); never overwrites."""
        fresh = lead.last_lead_msg_at is None and lead.notes_count == 0
        if not fresh or lead.source != "telegram" or lead.source_form or lead.source_utm:
            return False
        origin = origin_from_start_payload(payload, language_code)
        if origin.is_empty():
            return False
        lead.source_form = origin.form
        lead.source_utm = origin.utm
        lead.source_lang = lead.source_lang or origin.lang
        return True

    async def _origin(
        self, tg_user_id: int, payload: str | None, language_code: str | None
    ) -> None:
        """Payload that is only a source label (`pricing`, `src-google_cmp-spring`)."""
        async with self._sessions() as session, session.begin():
            identity = await repo.get_identity(session, tg_user_id)
            if identity is None or identity.lead_id is None:
                return
            lead = await repo.get_lead(session, identity.lead_id, for_update=True)
            if lead is None or lead.erased_at is not None:
                return
            if self._write_origin(lead, payload, language_code):
                await audit.record(
                    session,
                    audit.Actor.system(),
                    "lead.start_origin",
                    "lead",
                    lead.id,
                    after={"form": lead.source_form, "utm": lead.source_utm},
                )
                await events.publish(session, "lead.updated", lead_id=lead.id)

    async def _web(self, session: AsyncSession, lead: Lead) -> StartLinkResult:
        """Метка источника: только у только что созданного лида (без истории)."""
        if lead.source == "telegram" and lead.last_lead_msg_at is None and lead.notes_count == 0:
            lead.source = "web"
            await audit.record(
                session,
                audit.Actor.system(),
                "lead.start_web",
                "lead",
                lead.id,
                after={"source": "web"},
            )
            await events.publish(session, "lead.updated", lead_id=lead.id)
        return StartLinkResult()

    async def _deal(
        self, session: AsyncSession, lead: Lead, identity: TelegramIdentity, link: StartLink
    ) -> StartLinkResult:
        deal = None
        if identity.client_id is not None and identity.verified_at is not None and link.deal_id:
            deal = await session.scalar(
                select(Deal).where(
                    Deal.erp_deal_id == link.deal_id, Deal.client_id == identity.client_id
                )
            )
        if deal is None:
            await audit.record(
                session,
                audit.Actor.system(),
                "lead.start_deal_rejected",
                "lead",
                lead.id,
                after={"reason": "not_the_clients_request"},
            )
            logger.info("start_deal_rejected", lead_id=lead.id)
            return StartLinkResult()
        session.add(
            LeadNote(
                lead_id=lead.id,
                user_id=None,
                text=f"Клиент открыл бота из кабинета по заявке «{deal.title}».",
                visible_to_bot=False,
            )
        )
        lead.notes_count += 1
        await events.publish(session, "lead.updated", lead_id=lead.id)
        return StartLinkResult([client_texts.start_deal(lead.language, deal.title)])

    @staticmethod
    async def _give_to_bot(session: AsyncSession, target: Lead) -> bool:
        """A web request nobody has taken waits in `paused` only because the bot had no Telegram to
        write to. The client has come through the link, so the bot answers by the request: the
        waiting state is lifted before the merge (the merge keeps the stronger owner mode).
        A request a manager took, or with an open handoff, stays as it is. Returns True if given."""
        if not can_give_to_bot(
            target.owner_mode,
            target.assigned_user_id,
            has_open_escalation=await has_open_escalation(session, target.id),
        ):
            return False
        lead_parts.give_to_bot(target)
        await audit.record(
            session,
            audit.Actor.system(),
            "lead.start_link_bot_answers",
            "lead",
            target.id,
            after={"owner_mode": target.owner_mode},
        )
        return True

    @staticmethod
    async def _save_request_as_question(session: AsyncSession, survivor_id: int) -> bool:
        """The saved web request becomes the client's message of the Telegram chat: the dialog
        answers it as a question asked before the consent (`pending_question`)."""
        survivor = await repo.get_lead(session, survivor_id)
        if survivor is None or survivor.owner_mode != OwnerMode.BOT.value:
            return False
        text = (survivor.need_summary or "").strip()
        conversation = await repo.open_conversation(session, survivor.id)
        if not text or conversation is None:
            return False
        await message_log.add(
            session,
            conversation,
            role="lead",
            text=text,
            meta={"channel": "web", "saved_request": True},
        )
        return True

    async def _lead(
        self,
        session: AsyncSession,
        lead: Lead,
        identity: TelegramIdentity,
        link: StartLink,
        moment: datetime,
    ) -> StartLinkResult:
        target_id = verify_lead_link(self._key, link.raw or "", moment)
        stale = StartLinkResult([client_texts.start_link_stale(lead.language)])
        if target_id is None:
            logger.info("start_lead_link_invalid", lead_id=lead.id)
            return stale
        if target_id == lead.id:
            return StartLinkResult([client_texts.start_lead_bound(lead.language)], bound=True)
        # Lock the request before the one-time check: a second chat waits here and then sees the
        # first identity (`stale`), instead of both binding at once.
        target = await repo.get_lead(session, target_id, for_update=True)
        taken = await session.scalar(
            select(TelegramIdentity.id).where(TelegramIdentity.lead_id == target_id).limit(1)
        )
        if target is None or target.erased_at is not None or taken is not None:
            return stale  # одноразово: у запроса уже есть Telegram
        if lead.client_id or target.client_id:
            return stale  # запрос компании по ссылке не присоединяется, и клиента к запросу тоже
        given = await self._give_to_bot(session, target)
        if lead.stage in CLOSED_STAGES and target.stage not in CLOSED_STAGES:
            # The person's earlier card is closed and the request is live: merging would drop the
            # request into the closed card. The Telegram follows the new lead; the old one stays.
            identity.lead_id = target.id
            # The chat follows the request: without an open Telegram conversation of its own the
            # next message would start a brand-new lead and leave the request behind.
            chat = await repo.open_conversation(session, lead.id)
            has_chat = await repo.open_conversation(session, target.id) is not None
            if chat is not None and chat.tg_chat_id is not None and not has_chat:
                session.add(Conversation(lead_id=target.id, tg_chat_id=chat.tg_chat_id))
                await session.flush()
            await audit.record(
                session,
                audit.Actor.system(),
                "lead.start_link_rebound",
                "lead",
                target.id,
                after={"from_lead_id": lead.id},
            )
            await events.publish(session, "lead.updated", lead_id=target.id)
            await events.publish(session, "lead.updated", lead_id=lead.id)
            answer = given and await self._save_request_as_question(session, target.id)
            self._mark_link_entry(target, moment)
            return StartLinkResult([client_texts.start_lead_bound(target.language)], answer, True)
        outcome = await merge_with_lead(session, identity, target_id)
        if outcome is None:
            return stale
        await audit.record(
            session,
            audit.Actor.system(),
            "lead.start_link_bound",
            "lead",
            outcome.survivor_id,
            after={"absorbed": outcome.absorbed_id},
        )
        survivor = await repo.get_lead(session, outcome.survivor_id)
        language = survivor.language if survivor is not None else lead.language
        answer = given and await self._save_request_as_question(session, outcome.survivor_id)
        if survivor is not None:
            self._mark_link_entry(survivor, moment)
        return StartLinkResult([client_texts.start_lead_bound(language)], answer, True)

    @staticmethod
    def _mark_link_entry(lead: Lead, moment: datetime) -> None:
        """The person came by the signed link: the phone is asked only at the handoff (CHAN-3)."""
        lead.qualification = {**(lead.qualification or {}), LINK_ENTRY_KEY: moment.isoformat()}
