"""Новые источники лидов (M3-CRM-05, ARCHITECTURE §17): форма «Запрос» с сайта и ручное создание.

Веб-лид: без аутентификации, антиспам по `domain/web_form.py` (honeypot, подписанный токен,
окно по IP — пороги из `settings.web_form`), источник `web`, попадает во «Входящие» в «Без
ответственного» (`owner_mode=paused`, бот ему написать не может — Telegram-идентичности нет).
Повторный запрос с тем же номером/почтой не плодит карточек: текст уходит заметкой в существующую
открытую (закрытый лид — «Отказ»/«Без ответа»/«Клиент» — заявку не принимает: приходит новый лид в
«Новые» с фактом `qualification.previous_leads` — ссылкой на прежний);
почта и телефон карточки анонимным запросом не пишутся (второй канал не проверен — он в факте
`new_contacts`). Запрос от контакта клиента (точное совпадение всех контактов, роль покупателя)
уходит заметкой в открытый лид клиента, ответ 202 при этом нейтральный (`lead_id=null`).
После приёма (D1-9) в той же транзакции заводятся подтверждение клиенту (`client_notices`: письмо
или Telegram, SPEC-v3
§8) и срок первого ответа (`first_response_due_at`, `settings.web_form.first_response_sla_minutes`);
после коммита
`on_web_lead` ставит задачи очереди — отправка подтверждения, личное сообщение менеджерам, проверка
срока. Сбой постановки
задач запрос не отменяет: лид уже в «Входящих» (и в «Моей очереди» через `lead.created`).
Согласие на обработку ПДн (`consent: true`, DECISIONS Q-12) обязательно: у нового лида — это
`consent_given_at` с версией `WEB_CONSENT_VERSION` (бот всё равно спросит своё согласие — версия
другая); у существующей карточки согласие не перезаписывается, факт — в аудите `lead.web_request`.

Ручной лид: `phone` | `email` | `referral`, создавший менеджер становится ответственным
(стадия «В работе», как после «Забрать»). Совпадение телефона с лидом или контактом клиента —
409 с идентификатором найденного: фронт предлагает открыть, а не дублировать.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.domain.client_requests import platform_status_label
from app.domain.contacts import contact_email
from app.domain.errors import ConflictError, RateLimitedError, Reason, ValidationFailedError
from app.domain.lead_origin import build_origin
from app.domain.lead_repeat import (
    DUPLICATES_KEY,
    PREVIOUS_KEY,
    REPEAT_KEY,
    append_fact,
    compare_contacts,
    is_customer_form,
)
from app.domain.lead_sources import WEB_NOTE_MARK, LeadSource, normalize_phone_e164
from app.domain.stages import OwnerMode, Stage, TransitionSource, lead_number
from app.domain.web_form import (
    SlidingWindowLimiter,
    TokenVerdict,
    check_form_token,
    is_honeypot_filled,
    issue_form_token,
)
from app.models.leads import Conversation, Lead, LeadNote
from app.repositories import events
from app.repositories import lead_intake as repo
from app.repositories import leads as leads_repo
from app.schemas.lead_intake import ManualLeadIn, WebFormToken, WebLeadAccepted, WebLeadIn
from app.schemas.settings import AppSettings, WebFormSettings
from app.security import audit
from app.security.principal import Principal
from app.services import known_contact, lead_acting, message_log, stages, web_lead_sla
from app.services.client_notices import ClientNoticeService
from app.services.mail_domain import DomainVerdict, MailDomainChecker
from app.services.settings import SettingsService

logger = structlog.get_logger(__name__)

_HOUR_S = 3600
_SUMMARY_MAX = 2000
# Версия согласия из формы «Запрос» — не версия текста бота (`settings.texts.consent_version`):
# согласие формы — на обработку ПДн для связи, согласие бота — ещё и на обработку диалога ИИ.
WEB_CONSENT_VERSION = "web-form"
WEB_CHANNEL = LeadSource.WEB.value
_TOKEN_REASONS = {
    TokenVerdict.INVALID: Reason.FORM_TOKEN_INVALID,
    TokenVerdict.TOO_FAST: Reason.FORM_TOO_FAST,
    TokenVerdict.EXPIRED: Reason.FORM_TOKEN_EXPIRED,
}


def _phone(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    value = normalize_phone_e164(raw)
    if value is None:
        raise ValidationFailedError(
            "phone must be in international format", reason=Reason.INVALID_PHONE, field="phone"
        )
    return value


def _clean(value: str | None, limit: int) -> str | None:
    text = (value or "").strip()
    return text[:limit] if text else None


def _audit_view(lead: Lead) -> dict[str, object]:
    return {
        "source": lead.source,
        "stage": lead.stage,
        "owner_mode": lead.owner_mode,
        "assigned_user_id": lead.assigned_user_id,
        "has_phone": lead.phone_e164 is not None,
        "has_email": lead.email is not None,
        "company_name": lead.company_name,
        "source_form": lead.source_form,
        "source_utm": lead.source_utm,
    }


@dataclass(frozen=True, slots=True)
class WebLeadFollowUp:
    """Что поставить в очередь после коммита запроса с сайта (`on_web_lead`)."""

    lead_id: int
    notice_id: (
        int | None
    )  # подтверждение клиенту; None — не требуется (повтор) или нечем (`skipped`)
    sla_due_at: datetime | None  # срок первого ответа; None — у повторного запроса не заводится
    repeat: bool
    request_id: int | None = None  # сообщение повторного запроса: сигнал о нём, а не о «последнем»


FollowUpHook = Callable[[WebLeadFollowUp], Awaitable[None]]


class LeadIntakeService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: SettingsService,
        form_key: bytes,
        limiter: SlidingWindowLimiter | None = None,
        notices: ClientNoticeService | None = None,
        on_web_lead: FollowUpHook | None = None,
        mail_domains: MailDomainChecker | None = None,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._key = form_key
        self._limiter = limiter or SlidingWindowLimiter(limit=1, window_s=_HOUR_S)
        self._notices = notices
        self._on_web_lead = on_web_lead
        self._mail_domains = mail_domains

    async def _check_mail_domain(self, email: str | None) -> None:
        """422 `invalid_email` when the domain clearly cannot receive mail (no such domain, no MX
        and no address). DNS trouble never blocks: the lead is accepted."""
        if email is None or self._mail_domains is None:
            return
        verdict = await self._mail_domains.check(email.rpartition("@")[2])
        if verdict is DomainVerdict.MISSING:
            logger.info("lead_email_domain_missing", domain=email.rpartition("@")[2])
            raise ValidationFailedError(
                "e-mail domain does not exist",
                reason=Reason.INVALID_EMAIL,
                field="email",
                domain_missing=True,
            )

    async def form_token(self, now: datetime | None = None) -> WebFormToken:
        cfg = (await self._settings.get()).web_form
        moment = now or datetime.now(UTC)
        return WebFormToken(
            token=issue_form_token(self._key, moment),
            expires_at=moment + timedelta(minutes=cfg.token_ttl_minutes),
            min_fill_seconds=cfg.min_fill_seconds,
        )

    async def accepted(self, lead_id: int | None) -> WebLeadAccepted:
        """Answer for the «What next» screen: request number and first-response time."""
        if lead_id is None:
            return WebLeadAccepted(lead_id=None)
        cfg = (await self._settings.get()).web_form
        return WebLeadAccepted(
            lead_id=lead_id,
            request_number=f"L-{lead_id:04d}",
            first_response_minutes=cfg.first_response_sla_minutes,
        )

    async def submit_web(
        self, body: WebLeadIn, ip: str | None, now: datetime | None = None
    ) -> WebLeadAccepted:
        """Whole 202 answer. Who gets the signed bot link is `ClientNoticeService`'s rule; here
        it is only asked for, when the person chose Telegram."""
        lead_id, request_id = await self._create_web(body, ip, now)
        accepted = await self.accepted(lead_id)
        if lead_id is not None and body.reply_to == "telegram" and self._notices:
            accepted.telegram_url = await self._notices.submitter_link(lead_id, request_id, now)
        return accepted

    async def create_web(
        self, body: WebLeadIn, ip: str | None, now: datetime | None = None
    ) -> int | None:
        """202: id лида; None — honeypot (запрос молча отброшен). Ошибки антиспама — 422/429."""
        return (await self._create_web(body, ip, now))[0]

    async def _create_web(
        self, body: WebLeadIn, ip: str | None, now: datetime | None
    ) -> tuple[int | None, int | None]:
        """(id лида или None; сообщение повторного запроса, None — лид создан этим запросом)."""
        moment = now or datetime.now(UTC)
        full_cfg = await self._settings.get()
        cfg = full_cfg.web_form
        if is_honeypot_filled(body.website):
            logger.info("web_lead_honeypot", ip=ip)
            return None, None
        if not body.consent:
            # До антиспама: забытая галочка не расходует окно запросов по IP.
            raise ValidationFailedError(
                "consent to personal data processing is required",
                reason=Reason.CONSENT_REQUIRED,
                field="consent",
            )
        self._check_token(body, cfg, ip, moment)
        phone, email = _phone(body.phone), contact_email(body.email)
        if email is None and (cfg.require_email or body.reply_to == "email"):
            raise ValidationFailedError(
                "email is required", reason=Reason.EMAIL_REQUIRED, field="email"
            )
        if phone is None and email is None:
            raise ValidationFailedError(
                "phone or email is required", reason=Reason.CONTACT_REQUIRED, field="phone"
            )
        await self._check_mail_domain(email)
        # The per-IP window is spent only by a request that passed validation: a mistyped phone
        # must not eat one of the few hourly attempts of an office behind a single NAT.
        self._check_rate(cfg, ip, moment)
        text = body.text.strip()[: cfg.max_text_chars]
        async with self._sessions() as session, session.begin():
            existing = await _find_existing(session, phone, email, open_only=True)
            kind = "repeat"
            clients: list[tuple[int, str]] = []
            if existing is None:
                clients = await repo.clients_by_contact(session, phone=phone, email=email)
                existing = await _client_open_lead(session, body, phone, email)
                kind = "client_contact"
            if existing is not None:
                lead_id, request_id = await _repeat_request(
                    session, existing, body, text, ip, moment, kind=kind
                )
                notice = await self._plan(session, existing, request_id)
                follow_up = WebLeadFollowUp(
                    lead_id, notice, None, repeat=True, request_id=request_id
                )
                if kind == "client_contact":
                    # The anonymous answer must not reveal the client's lead: neutral receipt.
                    await self._follow_up(follow_up)
                    return None, None
            else:
                lead = await _new_web_lead(session, body, phone, email, text, ip, moment, full_cfg)
                await _link_previous(session, lead, phone, email, moment)
                if clients:
                    await _note_possible_duplicate(session, lead, body, clients, moment)
                notice = await self._plan(session, lead, None)
                follow_up = WebLeadFollowUp(
                    lead.id, notice, lead.first_response_due_at, repeat=False
                )
        await self._follow_up(follow_up)
        return follow_up.lead_id, follow_up.request_id

    async def _plan(self, session: AsyncSession, lead: Lead, request_id: int | None) -> int | None:
        """Подтверждение клиенту: id строки на отправку; None — слать нечем или уже подтверждено."""
        if self._notices is None:
            return None
        notice = await self._notices.plan_web_confirmation(session, lead, request_id)
        return notice.id if notice is not None and notice.status == "queued" else None

    async def _follow_up(self, follow_up: WebLeadFollowUp) -> None:
        if self._on_web_lead is None:
            return
        try:
            await self._on_web_lead(follow_up)
        except Exception:
            # Лид уже создан и виден в «Входящих»; потеря постановки задач — в лог, а не 500
            # клиенту.
            logger.exception("web_lead_follow_up_failed", lead_id=follow_up.lead_id)

    def _check_token(
        self, body: WebLeadIn, cfg: WebFormSettings, ip: str | None, now: datetime
    ) -> None:
        verdict = check_form_token(
            self._key,
            body.form_token,
            now,
            min_fill_s=cfg.min_fill_seconds,
            ttl_s=cfg.token_ttl_minutes * 60,
        )
        if verdict != TokenVerdict.OK:
            logger.info("web_lead_rejected", ip=ip, verdict=verdict.value)
            raise ValidationFailedError(
                "form token rejected", reason=_TOKEN_REASONS[verdict], field="form_token"
            )

    def _check_rate(self, cfg: WebFormSettings, ip: str | None, now: datetime) -> None:
        if not self._limiter.allow(ip or "unknown", now, limit=cfg.rate_limit_per_hour):
            logger.info("web_lead_rate_limited", ip=ip)
            raise RateLimitedError(
                "too many requests from this address", reason=Reason.RATE_LIMITED
            )

    async def create_manual(self, who: Principal, body: ManualLeadIn) -> int:
        """Лид по звонку/письму/рекомендации; создавший — ответственный, стадия «В работе»."""
        source = LeadSource(body.source)
        phone, email = _phone(body.phone), contact_email(body.email)
        _require_contact(source, phone, email)
        await self._check_mail_domain(email)
        async with self._sessions() as session, session.begin():
            await _reject_duplicates(session, phone, email)
            owner_id = await lead_acting.creator_as_owner(session, who)
            lead = Lead(
                display_name=body.name.strip()[:255],
                language=body.language,
                stage=Stage.NEW.value,
                owner_mode=(OwnerMode.HUMAN if owner_id else OwnerMode.PAUSED).value,
                assigned_user_id=owner_id,
                source=source.value,
                phone_e164=phone,
                email=email,
                company_name=_clean(body.company, 255),
                need_summary=_clean(body.need, _SUMMARY_MAX),
            )
            session.add(lead)
            await session.flush()
            await bus_events.lead_created(session, lead, who.actor)
            await stages.transition(
                session,
                lead,
                Stage.IN_PROGRESS,
                TransitionSource.USER,
                reason="created manually",
                actor_user_id=who.user_id,
            )
            await audit.record(
                session, who.actor, "lead.create", "lead", lead.id, after=_audit_view(lead)
            )
            await events.publish(session, "lead.updated", lead_id=lead.id, owner_mode="human")
            logger.info("lead_created_manually", lead_id=lead.id, user_id=who.user_id)
            return lead.id


async def _new_web_lead(
    session: AsyncSession,
    body: WebLeadIn,
    phone: str | None,
    email: str | None,
    text: str,
    ip: str | None,
    moment: datetime,
    cfg: AppSettings,
) -> Lead:
    """Карточка запроса с сайта: «Входящие» → «Без ответственного», срок первого ответа, аудит,
    события."""
    lead = Lead(
        display_name=body.name.strip()[:255],
        language=body.language,
        stage=Stage.NEW.value,
        owner_mode=OwnerMode.PAUSED.value,
        source=LeadSource.WEB.value,
        phone_e164=phone,
        email=email,
        company_name=_clean(body.company, 255),
        need_summary=text[:_SUMMARY_MAX],
        last_lead_msg_at=moment,
        consent_given_at=moment,
        consent_version=WEB_CONSENT_VERSION,
        first_response_due_at=web_lead_sla.due_at(cfg, moment),
        reply_to=body.reply_to,
    )
    origin = build_origin(
        form=body.form,
        page=body.page,
        referrer=body.referrer,
        utm=body.utm.model_dump() if body.utm else None,
        lang=body.landing_language or body.language,
    )
    lead.source_form = origin.form
    lead.source_page = origin.page
    lead.source_referrer = origin.referrer
    lead.source_utm = origin.utm
    lead.source_lang = origin.lang
    session.add(lead)
    await session.flush()
    await audit.record(
        session,
        audit.Actor(None, "system", ip),
        "lead.create_web",
        "lead",
        lead.id,
        after={**_audit_view(lead), **_consent_view(moment)},
    )
    await bus_events.lead_created(session, lead, audit.Actor.system())
    await _keep_site_request(session, lead, text)
    await events.publish(session, "lead.updated", lead_id=lead.id, owner_mode="paused")
    logger.info("web_lead_created", lead_id=lead.id, language=lead.language)
    # КОНТР-1а: форма от известного контакта компании — переписка компании, не свободный лид.
    await known_contact.apply(session, lead)
    return lead


def _require_contact(source: LeadSource, phone: str | None, email: str | None) -> None:
    if source == LeadSource.PHONE and phone is None:
        raise ValidationFailedError(
            "phone is required for a call", reason=Reason.CONTACT_REQUIRED, field="phone"
        )
    if source == LeadSource.EMAIL and email is None:
        raise ValidationFailedError(
            "email is required for an email lead", reason=Reason.CONTACT_REQUIRED, field="email"
        )
    if phone is None and email is None:
        raise ValidationFailedError(
            "phone or email is required", reason=Reason.CONTACT_REQUIRED, field="phone"
        )


async def _find_existing(
    session: AsyncSession, phone: str | None, email: str | None, *, open_only: bool = False
) -> Lead | None:
    lead = await repo.lead_by_phone(session, phone, open_only=open_only) if phone else None
    if lead is None and email:
        lead = await repo.lead_by_email(session, email, open_only=open_only)
    return lead


async def _link_previous(
    session: AsyncSession, lead: Lead, phone: str | None, email: str | None, moment: datetime
) -> None:
    """The earlier lead of this person is closed: the new one links to it, nothing is merged."""
    prior = (
        await repo.lead_by_phone(session, phone, exclude_lead_id=lead.id, closed_only=True)
        if phone
        else None
    )
    if prior is None and email:
        prior = await repo.lead_by_email(session, email, closed_only=True)
    if prior is None or prior.id == lead.id:
        return
    lead.qualification = append_fact(
        dict(lead.qualification or {}),
        PREVIOUS_KEY,
        {"lead_id": prior.id, "stage": prior.stage},
        now=moment,
    )
    await audit.record(
        session,
        audit.Actor.system(),
        "lead.previous_linked",
        "lead",
        lead.id,
        after={"previous_lead_id": prior.id, "previous_stage": prior.stage},
    )
    # The card shows notes only: a service note carries the link to the earlier lead.
    session.add(
        LeadNote(
            lead_id=lead.id,
            user_id=None,
            text=(
                f"Этот человек уже обращался: прежний лид {lead_number(prior.id)} "
                f"(стадия «{platform_status_label(prior.stage)}»)."
            ),
            visible_to_bot=False,
        )
    )
    lead.notes_count += 1


async def _reject_duplicates(session: AsyncSession, phone: str | None, email: str | None) -> None:
    """409 с идентификатором найденного: лид (по телефону или почте) или клиент (по телефону)."""
    lead = await _find_existing(session, phone, email)
    if lead is not None:
        raise ConflictError(
            "lead with this contact already exists",
            reason=Reason.LEAD_EXISTS,
            lead_id=lead.id,
            display_name=lead.display_name,
            field="phone" if phone and lead.phone_e164 == phone else "email",
        )
    client = await repo.client_by_phone(session, phone) if phone else None
    if client is not None:
        raise ConflictError(
            "client with this phone already exists",
            reason=Reason.CLIENT_EXISTS,
            client_id=client[0],
            client_name=client[1],
            field="phone",
        )
    by_email = await repo.clients_by_contact(session, phone=None, email=email) if email else []
    if by_email:
        raise ConflictError(
            "client with this email already exists",
            reason=Reason.CLIENT_EXISTS,
            client_id=by_email[0][0],
            client_name=by_email[0][1],
            field="email",
        )


def _consent_view(moment: datetime) -> dict[str, object]:
    return {"consent_given_at": moment.isoformat(), "consent_version": WEB_CONSENT_VERSION}


async def _client_open_lead(
    session: AsyncSession, body: WebLeadIn, phone: str | None, email: str | None
) -> Lead | None:
    """Open lead of the client the requester is — only for an exact, same-role match.

    Exact: ALL given contacts (phone and e-mail) belong to one contact of one client; one given
    contact must point to one client. Same role: the form is the buyers' one. Anything else
    creates a lead (the caller records a possible duplicate). Attaching writes no contacts.
    """
    if not is_customer_form(body.form):
        return None
    client_id = await repo.exact_client_of_contact(session, phone=phone, email=email)
    return await repo.open_lead_of_client(session, client_id) if client_id is not None else None


async def _note_possible_duplicate(
    session: AsyncSession,
    lead: Lead,
    body: WebLeadIn,
    clients: list[tuple[int, str]],
    moment: datetime,
) -> None:
    """A new lead whose phone/e-mail belongs to a client contact: a suggestion, nothing merged."""
    if len(clients) != 1:
        reason = "ambiguous"
    elif not is_customer_form(body.form):
        reason = "other_role"
    else:
        reason = "no_open_lead"
    lead.qualification = append_fact(
        dict(lead.qualification or {}),
        DUPLICATES_KEY,
        {"reason": reason, "client_ids": [c[0] for c in clients], "form": body.form},
        now=moment,
    )
    await audit.record(
        session,
        audit.Actor.system(),
        "lead.possible_duplicate",
        "lead",
        lead.id,
        after={"reason": reason, "client_ids": [c[0] for c in clients]},
    )


def _repeat_origin(body: WebLeadIn) -> dict[str, object]:
    origin = build_origin(
        form=body.form,
        page=body.page,
        referrer=body.referrer,
        utm=body.utm.model_dump() if body.utm else None,
        lang=body.landing_language or body.language,
    )
    facts: dict[str, object] = {
        "form": origin.form,
        "page": origin.page,
        "referrer": origin.referrer,
        "utm": origin.utm,
        "landing_language": origin.lang,
    }
    return {k: v for k, v in facts.items() if v}


async def _keep_site_request(session: AsyncSession, lead: Lead, text: str) -> None:
    """The client's own words of the first request, before anyone rewrites `need_summary`: the
    first message of the conversation, whole (`need_summary` is cut), with the time of the request
    (LEADS-WAIT-1)."""
    if not text:
        return
    conversation = Conversation(lead_id=lead.id, channel=WEB_CHANNEL, tg_chat_id=None)
    session.add(conversation)
    await session.flush()
    meta = {"channel": WEB_CHANNEL, "author_name": lead.display_name, "site_request": True}
    await message_log.add(session, conversation, role="lead", text=text, meta=meta)


async def _inbound_web_message(
    session: AsyncSession, lead: Lead, body: WebLeadIn, text: str, moment: datetime
) -> int:
    """A repeat web request is an incoming message of the lead's feed (channel `web`): the lead
    rises in the lists and waits for a reply (`last_lead_msg_at` is the one source of both).

    A bot-mode lead nobody leads has no list ("Mine" needs a manager, "No manager" needs `paused`)
    and the bot does not answer the web channel, so it goes to `paused` like a new web lead."""
    handed_over = lead.owner_mode == "bot" and lead.assigned_user_id is None
    if handed_over:
        lead.owner_mode = "paused"
    conversation = await leads_repo.open_conversation(session, lead.id, WEB_CHANNEL)
    if conversation is None:
        conversation = Conversation(lead_id=lead.id, channel=WEB_CHANNEL, tg_chat_id=None)
        session.add(conversation)
        await session.flush()
    meta: dict[str, object] = {"channel": WEB_CHANNEL, "author_name": body.name.strip()[:255]}
    message = await message_log.add(session, conversation, role="lead", text=text, meta=meta)
    lead.last_lead_msg_at = moment
    if handed_over:
        await events.publish(session, "lead.updated", lead_id=lead.id, owner_mode="paused")
    return message.id


async def _repeat_request(
    session: AsyncSession,
    lead: Lead,
    body: WebLeadIn,
    text: str,
    ip: str | None,
    moment: datetime,
    *,
    kind: str = "repeat",
) -> tuple[int, int]:
    """Повторный запрос с сайта от известного контакта — входящее сообщение в существующую карточку.

    Анонимная форма не доказывает владение второй почтой или телефоном: почта и телефон карточки
    НЕ пишутся никогда (совпал один канал — он уже записан, другой не проверен). Пустая компания
    заполняется; новые почта/телефон и отличающиеся значения — в заметке и в факте
    `qualification.repeat_requests` (`new_contacts`, `unverified`) для менеджера.
    Признаки происхождения повтора и версия согласия — туда же и в аудит. Согласие карточки не
    трогаем: у Telegram-лида, ещё не давшего согласие боту, оно открыло бы обработку диалога ИИ.
    """
    # Lock the card: the qualifier rewrites `qualification` concurrently.
    await session.refresh(lead, with_for_update=True)
    incoming = {
        "email": contact_email(body.email),
        "phone_e164": _phone(body.phone),
        "company_name": _clean(body.company, 255),
    }
    merge = compare_contacts(
        {
            "email": lead.email,
            "phone_e164": lead.phone_e164,
            "company_name": lead.company_name,
        },
        incoming,
    )
    for name, value in merge.filled.items():
        setattr(lead, name, value)
    # The text lives once, as the incoming message of the feed; a note is only for contacts that
    # differ from the card (the manager decides), and carries no copy of the text.
    if merge.differing:
        listed = "; ".join(f"{k}: {v}" for k, v in merge.differing.items())
        session.add(
            LeadNote(
                lead_id=lead.id,
                user_id=None,
                text=f"{WEB_NOTE_MARK}[new contacts — {listed}]"[:4000],
                visible_to_bot=False,
            )
        )
        await session.flush()
        lead.notes_count += 1
    message_id = await _inbound_web_message(session, lead, body, text, moment)
    if kind == "repeat" and not lead.need_summary:
        lead.need_summary = text[:_SUMMARY_MAX]
    fact: dict[str, object] = {
        "kind": kind,
        **_repeat_origin(body),
        "consent_version": WEB_CONSENT_VERSION,
        "filled": sorted(merge.filled),
    }
    if merge.differing:
        fact["new_contacts"] = merge.differing
        fact["unverified"] = True
    lead.qualification = append_fact(dict(lead.qualification or {}), REPEAT_KEY, fact, now=moment)
    await audit.record(
        session,
        audit.Actor(None, "system", ip),
        "lead.web_request",
        "lead",
        lead.id,
        after={
            "repeat": True,
            "kind": kind,
            "source": lead.source,
            "filled": merge.filled,
            "new_contacts": merge.differing,
            "origin": _repeat_origin(body),
            **_consent_view(moment),
        },
    )
    if merge.filled:
        await bus_events.lead_updated(session, lead, audit.Actor.system(), merge.filled)
    await events.publish(session, "lead.updated", lead_id=lead.id)
    logger.info("web_lead_repeat", lead_id=lead.id, kind=kind, filled=sorted(merge.filled))
    return lead.id, message_id
