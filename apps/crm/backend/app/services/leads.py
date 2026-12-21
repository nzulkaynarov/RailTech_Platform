"""Действия команды над лидом (SPEC §10.1, §8.2, ADR-0012).

Права на действие проверяет RBAC (`require`), здесь — объектные правила:
владелец лида, состояние эскалации, допустимость перехода стадии. Каждое
действие — одна транзакция с записью в `audit_log` и событием для SSE.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final, Literal

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.domain.backoffice import BackofficeMode, may_close_locally
from app.domain.business_hours import add_business_minutes
from app.domain.contacts import contact_email
from app.domain.errors import (
    ConflictError,
    ForbiddenError,
    InvalidTransitionError,
    NotFoundError,
    Reason,
    ValidationFailedError,
)
from app.domain.escalation import HANDED_OVER, HANDOFF_FROM
from app.domain.lead_access import may_acknowledge
from app.domain.lead_acting import Action, Decision, manager_joined_goes
from app.domain.lead_sources import normalize_phone_e164
from app.domain.mail_body import MailBodyError, render_mail_body
from app.domain.signature_sets import SigSet
from app.domain.stage_machine import stage_before_handoff
from app.domain.stages import OwnerMode, Stage, TransitionSource
from app.domain.text import staff_name
from app.models.leads import Lead
from app.models.qualification import Escalation
from app.repositories import cabinet_chat as cabinet_repo
from app.repositories import crm as crm_repo
from app.repositories import events, lead_contacts, lead_team
from app.repositories import leads as repo
from app.repositories import users as users_repo
from app.schemas.settings import Language
from app.security import audit
from app.security.principal import Principal
from app.services import (
    cabinet_chat,
    deals,
    lead_acting,
    lead_close_access,
    lead_contact_sync,
    lead_email_reply,
    lead_parts,
    lead_snooze,
    staff_notifications,
    stages,
)
from app.services import team as team_service
from app.services.close_reasons import CloseReasonSource
from app.services.escalation import OPEN_STATUSES, open_escalation
from app.services.lead_erase import LeadErasure, erase_in_session, forget_after_commit
from app.services.lead_messenger import DeliveryError, LeadMessenger
from app.services.mail import MailService
from app.services.settings import SettingsService

logger = structlog.get_logger(__name__)

EscalationChanged = Callable[[int], Awaitable[None]]
LeadAssigned = Callable[[int, int], Awaitable[None]]  # (lead_id, user_id) → канал и личка
# Telegram-чаты, чьё меню бота надо обновить сразу (после коммита, через очередь).
ChatsChanged = Callable[[list[int]], Awaitable[None]]
BackofficeModeProvider = Callable[[], Awaitable[BackofficeMode]]
Outcome = Literal["won", "lost"]
# Правка контактов в `changed_fields` события `lead.updated`: имена полей снимка лида; номер и
# почта в снимок не входят — остаются признаками.
_SNAPSHOT_FIELDS: Final[dict[str, str]] = {"name": "display_name", "company": "company_name"}
DiscardKind = Literal["spam", "test", "duplicate"]
# Причина отказа в сделке при «Спам», «Тест», «Дубль» (LH-1); код — `discarded_kind`.
DISCARD_REASONS: Final[dict[str, str]] = {"spam": "Спам", "test": "Тест", "duplicate": "Дубль"}
_active_escalation = lead_parts.active_escalation


def _no_channel_reason(blocked: str | None) -> Reason:
    """Подкод отказа «отвечать некуда»; `details.blocked` несёт ту же причину для экрана."""
    return {
        "no_consent": Reason.NO_CONSENT,
        "email_undeliverable": Reason.EMAIL_UNDELIVERABLE,
        "no_email_consent": Reason.NO_EMAIL_CONSENT,
    }.get(blocked or "", Reason.NO_REPLY_CHANNEL)


LANGUAGES: Final[dict[str, Language]] = {"ru": "ru", "uz": "uz", "en": "en"}


@dataclass(frozen=True, slots=True)
class _Changed:
    escalation_id: int | None = None
    chats: tuple[int, ...] = ()


class LeadService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: SettingsService,
        messenger: LeadMessenger,
        on_escalation_changed: EscalationChanged | None = None,
        on_assigned: LeadAssigned | None = None,
        on_escalation_reopened: EscalationChanged | None = None,
        on_chats_changed: ChatsChanged | None = None,
        backoffice_mode: BackofficeModeProvider | None = None,
        erase_attachments: Callable[[list[str]], Awaitable[None]] | None = None,
        forget_agent: Callable[[int], Awaitable[None]] | None = None,
        mail: MailService | None = None,
        close_reasons: CloseReasonSource | None = None,
    ) -> None:
        self._sessions = sessions
        # Справочник причин из ERP (DM-CLOSE-REASONS-1); без него отказ получает код OTHER.
        self._close_reasons = close_reasons
        self._mail = mail  # ответ лиду письмом (CH-1)
        # Режим жизненного цикла (ADR-0022): без провайдера — `local`, как до ансамбля.
        self._backoffice_mode = backoffice_mode
        self._settings = settings
        self._messenger = messenger
        self._on_escalation_changed = on_escalation_changed
        self._on_assigned = on_assigned
        self._on_escalation_reopened = on_escalation_reopened or on_escalation_changed
        self._on_chats_changed = on_chats_changed
        # «Тест» (LH-1): вложения и состояние агента бота стираются после коммита, как в `/delete`.
        self._erase_attachments = erase_attachments
        self._forget_agent = forget_agent

    async def take(self, who: Principal, lead_id: int) -> None:
        cfg = await self._settings.get()
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            if lead.owner_mode == OwnerMode.HUMAN and lead.assigned_user_id == who.user_id:
                return
            decision = await lead_acting.decide_for(session, lead, who, Action.TAKE)
            if decision.allowed and await lead_acting.person_or_none(session, who.user_id) is None:
                decision = Decision(False)  # a service account never becomes an owner
            if not decision.allowed:
                raise ConflictError(
                    "lead is already taken",
                    reason=Reason.LEAD_TAKEN,
                    assigned_user_id=lead.assigned_user_id,
                    assigned_user_name=await lead_parts.user_name(session, lead.assigned_user_id),
                    who_can=[p.model_dump() for p in await lead_acting.who_can(session, lead, who)],
                )
            on_behalf = decision.on_behalf_of
            escalation = await _active_escalation(session, lead_id)
            before = lead_parts.snapshot(lead)
            # OUT-A1: the client hears «менеджер подключился» only when a person first takes a CHAT
            # lead (Telegram, cabinet) from the bot; a colleague, deputy or override taker, a mail
            # lead and a hand-over are internal decisions.
            via = (await cabinet_repo.reply_vias(session, [lead]))[lead_id]
            say_joined = manager_joined_goes(lead.owner_mode, via.channel, lead.discarded_kind)
            # Из «Отказа» — снова в работу (ADR-0015); клиента и «Сделку» берут без смены стадии.
            if lead.stage not in (Stage.IN_PROGRESS, Stage.WON, Stage.CUSTOMER):
                await _move(session, lead, Stage.IN_PROGRESS, who, "taken by manager")
            lead.owner_mode = OwnerMode.HUMAN.value
            lead.assigned_user_id = who.user_id
            lead.snoozed_until = None
            # The manager answered the web request: the first-response deadline is met and must not
            # come back as «overdue / no manager» when the lead is returned to the bot.
            lead.first_response_due_at = None
            # Забрав отброшенный лид, сотрудник возвращает его в списки (LH-1).
            lead.discarded_kind = lead.duplicate_of_lead_id = lead.partner_application_id = None
            lead.handed_partner_company_id = lead.handed_partner_name = None
            lead.handed_partner_comment = None
            if escalation is not None:
                escalation.status = "taken"
                escalation.taken_by_user_id = who.user_id
                escalation.taken_at = datetime.now(UTC)
            changed = await self._finish(
                session, who, lead, "lead.take", before, escalation, on_behalf_of=on_behalf
            )
            language = LANGUAGES.get(lead.language, "ru")
        if say_joined:
            text = cfg.texts.manager_joined.get(
                language, manager=staff_name(who.full_name, language)
            )
            await self._messenger.send(lead_id, text, {"notice": "manager_joined"})
        await self._notify(changed)

    async def return_to_bot(self, who: Principal, lead_id: int, note: str | None) -> None:
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            on_behalf = await lead_acting.require_owner(session, lead, who, Action.RETURN_TO_BOT)
            if lead.owner_mode == OwnerMode.BOT:
                raise ConflictError(
                    "lead is already handled by the bot", reason=Reason.ALREADY_WITH_BOT
                )
            if lead_id not in await cabinet_repo.bot_channel_leads(session, [lead_id]):
                # Лид без Telegram (веб, почта, звонок): бот ему не пишет, из очереди он пропал бы.
                raise ConflictError(
                    "the bot has no chat with the lead", reason=Reason.NO_BOT_CHANNEL
                )
            before = lead_parts.snapshot(lead)
            if lead.stage in (Stage.HANDOFF, Stage.IN_PROGRESS):
                target = stage_before_handoff(await lead_parts.history(session, lead_id))
                await _move(session, lead, target, who, "returned to bot")
            lead.owner_mode = OwnerMode.BOT.value
            lead.assigned_user_id = None
            lead.snoozed_until = None
            # A manager handled the lead: the bot now leads it, the old deadline no longer applies.
            lead.first_response_due_at = None
            lead.consecutive_fallbacks = 0
            lead.bot_turns_without_progress = 0
            if note and note.strip():
                lead_parts.add_note(session, lead, who, note, visible_to_bot=True)
            escalation = await _active_escalation(session, lead_id)
            if escalation is not None:
                escalation.status, escalation.resolved_at = "returned", datetime.now(UTC)
                escalation.outcome = "returned_to_bot"
            changed = await self._finish(
                session, who, lead, "lead.return_to_bot", before, escalation, on_behalf_of=on_behalf
            )
            language = LANGUAGES.get(lead.language, "ru")
        cfg = await self._settings.get()
        text = cfg.texts.returned_to_bot.get(language, company=cfg.operator.name)
        await self._messenger.send(lead_id, text, {"notice": "returned_to_bot"})
        await self._notify(changed)

    async def hand_over(
        self,
        who: Principal,
        lead_id: int,
        user_id: int,
        note: str,
        request_type: str | None = None,
    ) -> None:
        """«Передать менеджеру» первой линией (D17G-1; research-standards §2.2 — с запиской).

        Механизм — передача бота (эскалация): открытая передача дополняется причиной `handed_over`
        и запиской, нет её — открывается новая со сроком реакции; лид получает ответственного, бот
        на паузе до «Забрать». Забрать её может только ответственный. Клиенту ничего не уходит;
        менеджеру — колокольчик и личное сообщение, записка — ещё и заметкой команды в ленте.
        """
        text = note.strip()
        if not text:
            raise ValidationFailedError("note is empty", field="note")
        cfg = await self._settings.get()
        now = datetime.now(UTC)
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            if not (await lead_acting.decide_for(session, lead, who, Action.HAND_OVER)).allowed:
                raise ConflictError(
                    "lead is already taken",
                    reason=Reason.LEAD_TAKEN,
                    assigned_user_id=lead.assigned_user_id,
                    assigned_user_name=await lead_parts.user_name(session, lead.assigned_user_id),
                    who_can=[p.model_dump() for p in await lead_acting.who_can(session, lead, who)],
                )
            if not await team_service.works_leads(session, user_id):
                raise ValidationFailedError(
                    "choose an active manager",
                    reason=Reason.INACTIVE_COLLEAGUE,
                    field="user_id",
                )
            before = lead_parts.snapshot(lead)
            escalation = await open_escalation(session, lead_id)
            hours = cfg.business_hours.domain()
            due = add_business_minutes(now, cfg.escalation.sla_minutes, hours)
            if escalation is None:
                escalation = Escalation(
                    lead_id=lead_id,
                    reason_codes=[HANDED_OVER],
                    priority="warm",
                    status="open",
                    sla_due_at=due,
                )
                session.add(escalation)
            else:
                codes = list(escalation.reason_codes or [])
                if HANDED_OVER not in codes:
                    escalation.reason_codes = [*codes, HANDED_OVER]
                if escalation.priority == "info":
                    escalation.priority = "warm"
                # Новый адресат — новый срок и напоминание; из «Отложить» — снова открыта.
                escalation.status, escalation.snoozed_until = "open", None
                escalation.sla_due_at, escalation.sla_notified_at = due, None
            escalation.reason_text = text
            escalation.handed_by_user_id = who.user_id
            escalation.request_type = request_type
            if Stage(lead.stage) in HANDOFF_FROM:
                await stages.transition(
                    session,
                    lead,
                    Stage.HANDOFF,
                    TransitionSource.TRIGGER,
                    reason=HANDED_OVER,
                    actor_user_id=who.user_id,
                )
            # Бот молчит, пока менеджер не заберёт (как у передачи бота); клиенту текста нет.
            lead.owner_mode = OwnerMode.PAUSED.value
            lead.assigned_user_id = user_id
            lead.snoozed_until = None
            lead_parts.add_note(session, lead, who, text, visible_to_bot=False)
            await session.flush()
            number = f"L-{lead_id:04d}"
            recipient = await users_repo.get(session, user_id)
            handed_by = await lead_parts.user_name(session, who.user_id)
            staff_notifications.add_in(
                session,
                [user_id],
                kind="lead_handed_over",
                tab="decisions",
                title=handed_over_title(
                    recipient.language if recipient is not None else "ru", handed_by, number
                ),
                subtitle=text,
                object_kind="lead",
                object_id=str(lead_id),
                object_number=number,
            )
            changed = await self._finish(session, who, lead, "lead.hand_over", before, escalation)
        await self._notify(changed, reopened=True)
        if self._on_assigned is not None:
            try:
                await self._on_assigned(lead_id, user_id)
            except Exception as exc:  # noqa: BLE001 — очередь недоступна; передача уже сохранена
                logger.warning("lead_hand_over_notify_failed", lead_id=lead_id, error=repr(exc))

    async def new_deal(self, who: Principal, lead_id: int) -> None:
        """Повторная продажа клиенту: customer → in_progress, ведёт тот, кто открыл (ADR-0015)."""
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            if lead.stage != Stage.CUSTOMER:
                raise InvalidTransitionError("new deal is opened for a customer only")
            decision = await lead_acting.require(session, lead, who, Action.TAKE)
            owner = await lead_acting.creator_as_owner(session, who)
            if owner is None:  # a service account never leads a lead
                raise ForbiddenError(
                    "a service account cannot lead a lead", reason=Reason.NOT_LEAD_OWNER
                )
            before = lead_parts.snapshot(lead)
            await _move(session, lead, Stage.IN_PROGRESS, who, "new deal")
            lead.owner_mode = OwnerMode.HUMAN.value
            lead.assigned_user_id = owner
            await deals.ensure_open_deal(session, lead, actor=who)  # Q-021
            changed = await self._finish(
                session,
                who,
                lead,
                "lead.new_deal",
                before,
                None,
                on_behalf_of=decision.on_behalf_of,
            )
        await self._notify(changed)

    async def assign(self, who: Principal, lead_id: int, user_id: int) -> None:
        """Передать лида коллеге: стадия не меняется, лид узнаёт имя нового менеджера.

        Держатель зоны (LID-4) передаёт лида человека из своей зоны другому человеку из своих зон
        или себе: лид у менеджера, который ещё не забрал его (передан, но не взят), остаётся на
        паузе и клиенту ничего не пишется."""
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            decision = await lead_acting.require(session, lead, who, Action.ASSIGN)
            team_hand_over = await lead_close_access.holds_owner_zone(session, lead, who)
            if lead_acting.assign_needs_take(lead, team_hand_over):
                raise ConflictError(
                    "take the lead before handing it over", reason=Reason.TAKE_FIRST
                )
            if team_hand_over and (
                user_id != who.user_id
                and not await lead_team.is_team_member(session, who.user_id, user_id)
            ):
                raise ValidationFailedError(
                    "choose a colleague from your zones",
                    reason=Reason.INACTIVE_COLLEAGUE,
                    field="user_id",
                )
            on_behalf = decision.on_behalf_of
            target = await users_repo.get(session, user_id)
            if target is None or not await team_service.works_leads(session, user_id):
                raise ValidationFailedError(
                    "choose an active manager",
                    reason=Reason.INACTIVE_COLLEAGUE,
                    field="user_id",
                )
            before = lead_parts.snapshot(lead)
            lead.assigned_user_id = user_id
            changed = await self._finish(
                session, who, lead, "lead.assign", before, None, on_behalf_of=on_behalf
            )
        await self._notify(changed)
        if self._on_assigned is not None:
            try:
                await self._on_assigned(lead_id, user_id)
            except Exception as exc:  # noqa: BLE001 — очередь недоступна; передача уже сохранена
                logger.warning("lead_assign_notify_failed", lead_id=lead_id, error=repr(exc))

    async def snooze(self, who: Principal, lead_id: int, until: datetime) -> None:
        lead_snooze.check_until(until, datetime.now(UTC))
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            await lead_acting.require(session, lead, who, Action.SNOOZE)
            escalation = await _active_escalation(session, lead_id)
            if escalation is None or escalation.status not in OPEN_STATUSES:
                raise ConflictError("no open escalation to snooze", reason=Reason.NO_OPEN_HANDOFF)
            before = lead_parts.snapshot(lead)
            escalation.status, escalation.snoozed_until = "snoozed", until
            lead.snoozed_until = until
            changed = await self._finish(session, who, lead, "lead.snooze", before, escalation)
        await self._notify(changed)

    async def unsnooze(self, who: Principal, lead_id: int) -> None:
        """«Вернуть из отложенных»: передача снова открыта, SLA заново; права — как у «Отложить»."""
        cfg = await self._settings.get()
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            await lead_acting.require(session, lead, who, Action.SNOOZE)
            escalation = await _active_escalation(session, lead_id)
            if escalation is None or escalation.status != "snoozed":
                raise ConflictError("no snoozed escalation", reason=Reason.NO_OPEN_HANDOFF)
            before = lead_parts.snapshot(lead)
            lead_snooze.reopen(escalation, lead, datetime.now(UTC), cfg)
            changed = await self._finish(session, who, lead, "lead.unsnooze", before, escalation)
        await self._notify(changed, reopened=True)

    async def acknowledge(self, who: Principal, lead_id: int) -> None:
        """«Принято к сведению» (аудит P0-1): закрыть информационную передачу лида у бота,
        не забирая его и не меняя стадию. Права — как у «Забрать» (RBAC)."""
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            escalation = await _active_escalation(session, lead_id)
            if escalation is None or not may_acknowledge(
                priority=escalation.priority, status=escalation.status
            ):
                raise ConflictError(
                    "no open info escalation to acknowledge", reason=Reason.NO_OPEN_HANDOFF
                )
            before = lead_parts.snapshot(lead)
            escalation.status, escalation.resolved_at = "closed", datetime.now(UTC)
            escalation.outcome, escalation.snoozed_until = "acknowledged", None
            escalation.taken_by_user_id = who.user_id
            lead.snoozed_until = None
            changed = await self._finish(session, who, lead, "lead.acknowledge", before, escalation)
        await self._notify(changed)

    async def close(
        self,
        who: Principal,
        lead_id: int,
        outcome: Outcome,
        reason: str | None,
        *,
        amount: Decimal | None = None,
        lost_reason: str | None = None,
    ) -> None:
        cfg = await self._settings.get()
        mode = await self._backoffice_mode() if self._backoffice_mode else BackofficeMode.LOCAL
        # Справочник — до транзакции: сеть к ERP не держит соединение с базой.
        reasons = (
            await self._close_reasons.get()
            if outcome == "lost" and self._close_reasons is not None
            else []
        )
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            access = await lead_acting.require_closer(session, lead, who)
            on_behalf = access.on_behalf
            if not may_close_locally(mode, outcome):
                # ADR-0022: с коннектором ERP выигрыш решает бэк-офис (`deal.won`), не кнопка CRM.
                raise ConflictError(
                    "won is decided by the back office", reason=Reason.WON_DECIDED_BY_ERP
                )
            if lead.stage in (Stage.LOST, Stage.WON, Stage.CUSTOMER):
                raise InvalidTransitionError(
                    "take the lead before closing it", reason=Reason.TAKE_FIRST
                )
            before = lead_parts.snapshot(lead)
            if (
                lead.stage != Stage.IN_PROGRESS
                or lead_close_access.current_owner(lead) != who.user_id
            ):
                # Лид без владельца или чужой: сначала он переходит к закрывающему.
                if lead.stage != Stage.IN_PROGRESS:
                    await _move(session, lead, Stage.IN_PROGRESS, who, "taken to close")
                lead.owner_mode = OwnerMode.HUMAN.value
                # Only a person leads: a service account closing it leaves the owner as it was.
                lead.assigned_user_id = (
                    await lead_acting.creator_as_owner(session, who) or lead.assigned_user_id
                )
            target = Stage.WON if outcome == "won" else Stage.LOST
            await _move(session, lead, target, who, reason or outcome)
            # Сделка лида закрывается в той же транзакции (ADR-0019).
            await deals.apply_lead_outcome(
                session,
                who,
                lead,
                outcome,
                cfg.deals,
                reasons,
                reason_code=lost_reason,
                amount=amount,
            )
            # Итог зафиксирован — диалог снова ведёт бот, иначе лид пишет в тишину.
            # Владелец остаётся: он ответственный за клиента после сделки.
            lead.owner_mode = OwnerMode.BOT.value
            lead.snoozed_until = None
            lead.consecutive_fallbacks = 0
            lead.bot_turns_without_progress = 0
            if lead.client_id is not None:
                # Повторная сделка клиента: итог записан, лид снова клиент (ADR-0015).
                await stages.transition(
                    session, lead, Stage.CUSTOMER, TransitionSource.SYSTEM, reason="repeat deal"
                )
            escalation = await _active_escalation(session, lead_id)
            if escalation is not None:
                escalation.status, escalation.resolved_at = "closed", datetime.now(UTC)
                escalation.outcome = outcome
            await lead_close_access.note_other_closer(session, lead, who, access)
            if reason and reason.strip():
                lead_parts.add_note(session, lead, who, reason, visible_to_bot=False)
            changed = await self._finish(
                session,
                who,
                lead,
                f"lead.close_{outcome}",
                before,
                escalation,
                on_behalf_of=on_behalf,
            )
        await self._notify(changed)

    async def hand_to_partner(
        self,
        who: Principal,
        lead_id: int,
        partner_company_id: int,
        partner_name: str,
        comment: str | None,
    ) -> None:
        """«Передан партнёру» (LEAD-CLOSE-2): лид закрыт исходом, который не выигрыш и не отказ.

        Право — как у «Закрыть». Партнёр хранится внешним id ERP, имя — для карточки. Сделка лида
        остаётся как есть (не проигранная продажа; сводки такие лиды пропускают). Клиенту, партнёру
        и боту ничего не отправляется: письма и приглашения здесь нет.
        """
        name = partner_name.strip()
        if not name:
            raise ValidationFailedError("partner is required", field="partner_company_id")
        note = (comment or "").strip() or None
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            access = await lead_acting.require_closer(session, lead, who)
            on_behalf = access.on_behalf
            if lead.discarded_kind is not None or lead.stage in (
                Stage.LOST,
                Stage.WON,
                Stage.CUSTOMER,
            ):
                raise InvalidTransitionError(
                    "the lead is already closed", reason=Reason.REQUEST_NOT_ALLOWED
                )
            before = lead_parts.snapshot(lead)
            await _move(session, lead, Stage.LOST, who, "handed to a partner")
            lead.discarded_kind = "handed_partner"
            lead.handed_partner_company_id = partner_company_id
            lead.handed_partner_name = name
            lead.handed_partner_comment = note
            lead.owner_mode = OwnerMode.BOT.value
            lead.snoozed_until = None
            escalation = await _active_escalation(session, lead_id)
            if escalation is not None:
                escalation.status, escalation.resolved_at = "closed", datetime.now(UTC)
                escalation.outcome = "handed_to_partner"
            await lead_close_access.note_other_closer(session, lead, who, access)
            history = f"Передан партнёру «{name}»" + (f": {note}" if note else "")
            lead_parts.add_note(session, lead, who, history, visible_to_bot=False)
            changed = await self._finish(
                session,
                who,
                lead,
                "lead.hand_to_partner",
                before,
                escalation,
                on_behalf_of=on_behalf,
                extra={"partner_company_id": partner_company_id, "partner_name": name},
            )
        await self._notify(changed)

    async def discard(
        self,
        who: Principal,
        lead_id: int,
        kind: DiscardKind,
        duplicate_of: int | None = None,
    ) -> None:
        """«Спам», «Тест», «Дубль» (LH-1): лид закрыт отказом с системной причиной и скрыт из
        активных списков. `test` ещё и обезличивается (`erase_lead`); `duplicate` ссылается на
        оставшийся лид (простая ссылка, без склейки). Клиента и «Сделку» так не закрывают."""
        cfg = await self._settings.get()
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            access = await lead_acting.require_closer(session, lead, who)
            on_behalf = access.on_behalf
            if lead.discarded_kind is not None:
                raise InvalidTransitionError("lead is already discarded")
            if kind == "duplicate":
                await _check_duplicate_target(session, lead_id, duplicate_of)
            elif duplicate_of is not None:
                raise ValidationFailedError("duplicate_of is for a duplicate only", field="kind")
            before = lead_parts.snapshot(lead)
            now = datetime.now(UTC)
            await _move(session, lead, Stage.LOST, who, f"discarded: {kind}")
            lead.discarded_kind = kind
            lead.duplicate_of_lead_id = duplicate_of if kind == "duplicate" else None
            lead.owner_mode = OwnerMode.BOT.value
            lead.snoozed_until = None
            await deals.close_open_deal_lost(session, who, lead, DISCARD_REASONS[kind])
            escalation = await _active_escalation(session, lead_id)
            erased: LeadErasure | None = None
            if kind != "test":  # у «Теста» истории не остаётся: лид обезличен
                await lead_close_access.note_other_closer(session, lead, who, access)
            if kind == "test":
                # Как `/delete` в боте: кабинет, передачи, контакты, Telegram, `lead.erased`.
                erased = await erase_in_session(session, lead, cfg, who.actor, now)
            if escalation is not None:
                escalation.status, escalation.resolved_at = "closed", now
                escalation.outcome = f"discarded_{kind}"
            changed = await self._finish(
                session,
                who,
                lead,
                f"lead.discard_{kind}",
                before,
                escalation,
                on_behalf_of=on_behalf,
            )
        await self._notify(changed)
        if erased is not None:
            await forget_after_commit(
                lead_id, erased.keys, self._forget_agent, self._erase_attachments
            )
            for escalation_id, _ in erased.moved:  # перенесённая передача — пост и SLA у якоря
                await self._notify(_Changed(escalation_id), reopened=True)

    async def update_contacts(
        self, who: Principal, lead_id: int, fields: dict[str, str | None]
    ) -> list[lead_contacts.Duplicate]:
        """Правка имени, телефона, почты и компании (LH-1). Телефон — тем же нормализатором, что и
        форма сайта; почта — нижний регистр и формат. Дубль — предупреждение в ответе, не отказ."""
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            on_behalf = await lead_acting.require_owner(session, lead, who, Action.EDIT)
            before = _contacts_view(lead)
            changed = _apply_contacts(lead, fields)
            if lead.source != "telegram" and lead.phone_e164 is None and lead.email is None:
                raise ValidationFailedError(
                    "phone or email is required", reason=Reason.CONTACT_REQUIRED, field="phone"
                )
            duplicates = (
                await lead_contacts.duplicates(
                    session,
                    lead.id,
                    lead.phone_e164 if "phone" in changed else None,
                    lead.email if "email" in changed else None,
                )
                if changed
                else []
            )
            if changed:
                after = _contacts_view(lead)
                if on_behalf is not None:
                    after = {**after, "on_behalf_of_user_id": on_behalf}
                await audit.record(
                    session,
                    who.actor,
                    "lead.update_contacts",
                    "lead",
                    lead.id,
                    before=before,
                    after={**after, "fields": sorted(changed)},
                )
                await events.publish(
                    session, "lead.updated", lead_id=lead.id, owner_mode=lead.owner_mode
                )
                await bus_events.lead_updated(
                    session, lead, who.actor, sorted(_SNAPSHOT_FIELDS.get(f, f) for f in changed)
                )
                await lead_contact_sync.sync_to_contact(session, lead, changed, who.actor)
        return duplicates

    async def add_note(self, who: Principal, lead_id: int, text: str, visible_to_bot: bool) -> int:
        if not text.strip():
            raise ValidationFailedError("note is empty", field="text")
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            note = lead_parts.add_note(session, lead, who, text, visible_to_bot=visible_to_bot)
            await session.flush()
            await audit.record(
                session,
                who.actor,
                "lead.note",
                "lead",
                lead_id,
                after={"note_id": note.id, "visible_to_bot": visible_to_bot},
            )
            await events.publish(session, "lead.updated", lead_id=lead_id)
            return note.id

    async def reply(
        self,
        who: Principal,
        lead_id: int,
        text: str,
        *,
        client_message_id: str | None = None,
        body: dict[str, Any] | None = None,
        cc: list[str] | None = None,
        via: str | None = None,
        on_taken: Callable[[], None] | None = None,
        signature_set: SigSet | None = None,
    ) -> int:
        """`on_taken` — вызывается сразу после того, как этот ответ взял свободного лида (RESP-1):
        «взял лида — бот просит номер» одно правило и для «Взять», и для первого ответа."""
        message_id, fresh, on_behalf = await self._reply(
            who, lead_id, text, client_message_id, body, cc, via, on_taken, signature_set
        )
        if fresh:
            # Аудит — после успешной отправки: отказ канала записью «ответил» не становится.
            async with self._sessions() as session, session.begin():
                await audit.record(
                    session,
                    who.actor,
                    "lead.reply",
                    "lead",
                    lead_id,
                    after={"on_behalf_of_user_id": on_behalf} if on_behalf is not None else None,
                )
        return message_id

    async def _reply(
        self,
        who: Principal,
        lead_id: int,
        text: str,
        client_message_id: str | None,
        structured: dict[str, Any] | None = None,
        cc: list[str] | None = None,
        shown_via: str | None = None,
        on_taken: Callable[[], None] | None = None,
        signature_set: SigSet | None = None,
    ) -> tuple[int, bool, int | None]:
        """Ответ лиду: (id сообщения, отправлено этим вызовом, за кого ответил заместитель).

        `structured` (MAIL-ED2) — тело письма из редактора: текстовая часть и HTML собираются
        из одного дерева; в Telegram, кабинет и переписку идёт текстовая часть."""
        html: str | None = None
        if structured is not None:
            try:
                rendered = render_mail_body(structured)
            except MailBodyError as exc:
                raise ValidationFailedError(str(exc), field="body") from None
            text, html = rendered.text, rendered.html
        body = text.strip()
        if not body or len(body) > 4000:
            raise ValidationFailedError("message must be 1..4000 characters", field="text")
        if client_message_id is not None:  # «Повторить» после обрыва: ответ уже ушёл — не дублируем
            async with self._sessions() as session:
                done = await crm_repo.reply_by_key(session, lead_id, client_message_id)
            state = (done.meta or {}).get("delivery") if done is not None else None
            if done is not None and state == "unconfirmed":
                raise ConflictError("delivery is not confirmed", reason=Reason.DELIVERY_UNCONFIRMED)
            if done is not None and state != "sending":
                return done.id, False, None  # уже доставлен раньше: «лид отвечен» не сдвигаем
        async with self._sessions() as session:
            lead = await _lead(session, lead_id)
            decision = await lead_acting.require(session, lead, who, Action.REPLY)
            # Channel first: a refusal must not move the lead to the clicker.
            first_via = (await cabinet_repo.reply_vias(session, [lead]))[lead_id]
            if first_via.channel is None:
                raise ConflictError(
                    "no channel to reply to the lead",
                    reason=_no_channel_reason(first_via.blocked),
                    blocked=first_via.blocked,
                )
            if shown_via is not None and shown_via != first_via.channel:
                # The screen showed another channel: nothing moves before the user sees it.
                raise ConflictError(
                    "the reply channel changed since the screen was loaded",
                    reason=Reason.REPLY_CHANNEL_CHANGED,
                )
            if first_via.channel == lead_email_reply.EMAIL:
                # No mail, no take: a refusal after the take would give the lead to the clicker
                # although nothing went to the client.
                if self._mail is None:
                    raise ConflictError("mail is not available", reason=Reason.SMTP_NOT_CONFIGURED)
                await self._mail.ensure_configured()
            # A free lead (no owner, or a service/inactive one) is taken by the reply too.
            needs_take = lead.owner_mode != OwnerMode.HUMAN or decision.via == "free"
        if needs_take:
            await self.take(who, lead_id)  # RESP-1: the first reply takes a free or paused lead
            if on_taken is not None:
                on_taken()
        async with self._sessions() as session, session.begin():
            lead = await _lead(session, lead_id)
            if lead.owner_mode != OwnerMode.HUMAN:
                raise ConflictError("take the lead before replying", reason=Reason.TAKE_FIRST)
            on_behalf = await lead_acting.require_owner(session, lead, who, Action.REPLY)
            # Канал ответа решает правило CRM (CH-1): последний входящий, иначе любой доступный,
            # иначе почта; без канала — отказ с причиной, а не «Telegram не ответил».
            via = (await cabinet_repo.reply_vias(session, [lead]))[lead_id]
            channel = via.channel
            if channel is None:
                raise ConflictError(
                    "no channel to reply to the lead",
                    reason=_no_channel_reason(via.blocked),
                    blocked=via.blocked,
                )
            if shown_via is not None and shown_via != channel:
                # Экран показывал другой канал (и копию к нему): ничего не уходит, пока сотрудник не
                # увидит, куда пойдёт ответ.
                raise ConflictError(
                    "the reply channel changed since the screen was loaded",
                    reason=Reason.REPLY_CHANNEL_CHANGED,
                )
        if channel == lead_email_reply.EMAIL:
            if self._mail is None:
                raise ConflictError("mail is not available", reason=Reason.SMTP_NOT_CONFIGURED)
            # Без почты отказ — до записи в журнал писем: иначе строка `skipped_no_smtp` уйдёт позже
            # «Отправить пропущенные», а повторы наплодят дублей.
            await self._mail.ensure_configured()
            email_id = await lead_email_reply.send_reply(
                self._sessions,
                self._mail,
                lead_id,
                body,
                client_message_id,
                sent_by_user_id=who.user_id,
                on_behalf_of=on_behalf,
                html=html,
                settings=self._settings,
                cc=cc,
                signature_set=signature_set,
            )
            return email_id, True, on_behalf
        if channel == cabinet_repo.CABINET:
            cabinet_id, _ = await cabinet_chat.send_reply(
                self._sessions,
                lead_id,
                body,
                client_message_id,
                sent_by_user_id=who.user_id,
                on_behalf_of=on_behalf,
            )
            return cabinet_id, True, on_behalf
        if client_message_id is not None:
            reply = await self._messenger.send_once(
                lead_id,
                body,
                client_message_id,
                sent_by_user_id=who.user_id,
                on_behalf_of=on_behalf,
            )
            message_id = reply.message_id if reply is not None else None
            delivered_now = reply is not None and reply.delivered_now
        else:
            message_id = await self._messenger.send(
                lead_id,
                body,
                {"mode": "manager", **_behalf_meta(on_behalf)},
                role="manager",
                sent_by_user_id=who.user_id,
            )
            delivered_now = message_id is not None
        if message_id is None:
            raise DeliveryError("telegram delivery failed")
        if delivered_now:
            # «Лид отвечен» — только после доставки (B-013): при отказе Telegram он «ждёт ответа».
            async with self._sessions() as session, session.begin():
                lead = await _lead(session, lead_id)
                lead.last_human_msg_at = datetime.now(UTC)
        return message_id, delivered_now, on_behalf

    async def _finish(
        self,
        session: AsyncSession,
        who: Principal,
        lead: Lead,
        action: str,
        before: dict[str, Any],
        escalation: Escalation | None,
        *,
        on_behalf_of: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> _Changed:
        after = {**lead_parts.snapshot(lead), **(extra or {})}
        if on_behalf_of is not None:  # заместитель за владельца (СЦ-9 P12)
            after = {**after, "on_behalf_of_user_id": on_behalf_of}
        await audit.record(session, who.actor, action, "lead", lead.id, before=before, after=after)
        await events.publish(session, "lead.updated", lead_id=lead.id, owner_mode=lead.owner_mode)
        if before.get("assigned_user_id") != lead.assigned_user_id:
            await bus_events.lead_updated(session, lead, who.actor, ["assigned_user"])
        if escalation is not None:
            await events.publish(
                session,
                "escalation.updated",
                lead_id=lead.id,
                escalation_id=escalation.id,
                status=escalation.status,
            )
        logger.info(action.replace(".", "_"), lead_id=lead.id, user_id=who.user_id)
        # Меню бота зависит от режима (`domain/bot_menu.menu_variant`): сменился — обновить сразу.
        menu = before.get("owner_mode") != lead.owner_mode
        chats = tuple(await repo.chats_of_lead(session, lead.id)) if menu else ()
        return _Changed(escalation.id if escalation is not None else None, chats)

    async def _notify(self, changed: _Changed, *, reopened: bool = False) -> None:
        """Пост в канале; `reopened` — ещё и проверка SLA в новый срок (как у новой передачи)."""
        await notify_chats(self._on_chats_changed, list(changed.chats))
        hook = self._on_escalation_reopened if reopened else self._on_escalation_changed
        if changed.escalation_id is not None and hook is not None:
            try:
                await hook(changed.escalation_id)
            except Exception as exc:  # noqa: BLE001 — очередь недоступна; пост обновит следующий sync
                logger.warning(
                    "escalation_notify_failed",
                    escalation_id=changed.escalation_id,
                    error=type(exc).__name__,
                )


async def notify_chats(hook: ChatsChanged | None, chats: list[int]) -> None:
    """После коммита: меню чатов в очередь; недоступная очередь не отменяет действие CRM
    (меню всё равно обновится со следующим сообщением лида — `bot/status.py`)."""
    if not chats or hook is None:
        return
    try:
        await hook(chats)
    except Exception as exc:  # noqa: BLE001 — действие уже сохранено
        logger.warning("chat_menu_enqueue_failed", chats=len(chats), error=type(exc).__name__)


async def _check_duplicate_target(
    session: AsyncSession, lead_id: int, duplicate_of: int | None
) -> None:
    """Дубль указывает на другой живой лид, который не отброшен сам."""
    if duplicate_of is None or duplicate_of == lead_id:
        raise ValidationFailedError("choose the lead this one duplicates", field="duplicate_of")
    target = await repo.get_lead(session, duplicate_of)
    if target is None or target.erased_at is not None or target.discarded_kind is not None:
        raise ValidationFailedError("choose the lead this one duplicates", field="duplicate_of")


def _contacts_view(lead: Lead) -> dict[str, Any]:
    """Контакты для журнала: номер и почта — признаком наличия, как в журнале приёма заявок."""
    return {
        "name": lead.display_name,
        "company_name": lead.company_name,
        "has_phone": lead.phone_e164 is not None,
        "has_email": lead.email is not None,
    }


def _apply_contacts(lead: Lead, fields: dict[str, str | None]) -> set[str]:
    """Нормализует и записывает названные поля; возвращает те, что изменились."""
    changed: set[str] = set()
    for name, raw in fields.items():
        text = (raw or "").strip()
        if name == "name":
            if not text:
                raise ValidationFailedError("name is required", field="name")
            value: str | None = text[:255]
            attr = "display_name"
        elif name == "phone":
            value = normalize_phone_e164(text) if text else None
            if text and value is None:
                raise ValidationFailedError(
                    "phone must be in international format",
                    reason=Reason.INVALID_PHONE,
                    field="phone",
                )
            attr = "phone_e164"
        elif name == "email":
            value, attr = contact_email(text), "email"
        elif name == "company":
            value, attr = (text[:255] or None), "company_name"
        else:
            raise ValidationFailedError("unknown field", field=name)
        if getattr(lead, attr) != value:
            setattr(lead, attr, value)
            changed.add(name)
    return changed


async def _lead(session: AsyncSession, lead_id: int) -> Lead:
    lead = await repo.get_lead(session, lead_id, for_update=True)
    if lead is None or lead.erased_at is not None:
        raise NotFoundError("lead not found")
    return lead


# Колокольчик получателя передачи — на его языке интерфейса и с именем того, кто передал.
_HANDED_OVER_TITLE: Final[dict[str, str]] = {
    "ru": "Вам передан лид {number}",
    "en": "Lead {number} was handed over to you",
    "uz": "Sizga {number} lidi topşirildi",
}


def handed_over_title(language: str, handed_by: str | None, number: str) -> str:
    title = _HANDED_OVER_TITLE.get(language, _HANDED_OVER_TITLE["ru"]).format(number=number)
    return f"{title} · {handed_by}" if handed_by else title


def _behalf_meta(owner_id: int | None) -> dict[str, int]:
    return {} if owner_id is None else {"on_behalf_of_user_id": owner_id}


async def _move(
    session: AsyncSession, lead: Lead, target: Stage, who: Principal, reason: str
) -> None:
    decision = await stages.transition(
        session, lead, target, TransitionSource.USER, reason=reason, actor_user_id=who.user_id
    )
    if not decision.allowed:
        raise InvalidTransitionError(decision.reason or "transition not allowed")
