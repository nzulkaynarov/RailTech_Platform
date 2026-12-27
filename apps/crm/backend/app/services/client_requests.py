"""«Создать заявку» из лида и из клиента (CRM-03, W16-D1-2; SPEC-v3 §3.1 шаг 2, §7.2).

Одна транзакция CRM: лид → клиент (компания с ИНН — существующая или новая), контакт с каналом
(e-mail не обязателен), заявка — строка `deals` с сутью, срочностью, контактом и файлом письма
директору (id файла EDS); стадия лида — `customer` из любой активной стадии, менеджер —
ответственный за переписку, диалог ведёт бот (сервисный режим), активная передача закрывается. В ERP
заявка уходит задачей после коммита (`tasks/erp_requests.py`, `services/erp_requests.py`): клиента,
ещё не переданного в ERP, задача сначала передаёт, затем создаёт заявку (шов 0.9.0); ERP
регистрирует письмо ВХ директору в EDS. Согласие обязательно: из бота или отметка сотрудника (D-8).
"""

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bus import events as bus_events
from app.domain.backoffice import BackofficeMode
from app.domain.client_requests import may_create_request
from app.domain.erp_handoff import PENDING
from app.domain.errors import (
    ConflictError,
    InvalidTransitionError,
    NotFoundError,
    Reason,
    ValidationFailedError,
)
from app.domain.lead_acting import Action
from app.domain.lead_sources import LeadSource
from app.domain.stages import OwnerMode, Stage, TransitionSource
from app.models.clients import Client, ClientContact
from app.models.deals import Deal
from app.models.leads import Lead, TelegramIdentity
from app.repositories import events
from app.repositories import leads as leads_repo
from app.schemas.client_requests import (
    InviteTargetIn,
    InviteTargetOut,
    RequestCompanyIn,
    RequestCreate,
    RequestCreated,
)
from app.security import audit
from app.security.principal import Principal
from app.services import deals as deals_service
from app.services import lead_acting, lead_parts, stages
from app.services.clients import _bind_identities, _require_consent
from app.services.erp_acceptance_code import contact_telegram
from app.services.lead_consent import LeadConsentService, apply_manual_consent
from app.services.leads import ChatsChanged, notify_chats
from app.services.portal_invites import (
    primary_contact,
    reach_of,
    requested_channel,
)
from app.services.request_contacts import _email, _phone
from app.services.request_contacts import request_contact as _contact

logger = structlog.get_logger(__name__)

BackofficeModeProvider = Callable[[], Awaitable[BackofficeMode]]
# Поставить заявку в ERP (`tasks.erp_requests`): (deal_id, client_id, user_id).
RequestEnqueue = Callable[[int, int, int], Awaitable[object]]


@dataclass(frozen=True, slots=True)
class _Done:
    result: RequestCreated
    chats: list[int] = field(default_factory=list)

    @property
    def created(self) -> bool:
        return self.result.created


class ClientRequestService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        backoffice_mode: BackofficeModeProvider,
        enqueue: RequestEnqueue | None,
        on_chats_changed: ChatsChanged | None = None,
    ) -> None:
        self._sessions = sessions
        self._mode = backoffice_mode
        self._enqueue = enqueue
        self._on_chats_changed = on_chats_changed
        self._consent = LeadConsentService(sessions)

    async def create_from_lead(
        self, who: Principal, lead_id: int, body: RequestCreate
    ) -> RequestCreated:
        """«Создать заявку» из лида: лид становится клиентом, заявка уходит в ERP задачей после
        коммита."""
        await self._require_erp()
        if body.consent is not None:
            await self._consent.record(who, lead_id, body.consent.method, body.consent.comment)
        try:
            async with self._sessions() as session, session.begin():
                done = await self._from_lead_tx(session, who, lead_id, body)
        except IntegrityError:
            # Параллельный повтор с тем же `request_key` вставил заявку первым (UNIQUE) — отдаём её.
            done = await self._repeat(body.request_key, lead_id=lead_id)
        return await self._after_commit(done, who)

    async def create_for_client(
        self, who: Principal, client_id: int, body: RequestCreate
    ) -> RequestCreated:
        """«Новая заявка для клиента»: из карточки клиента; лид клиента (последний) — для ленты и
        бота."""
        await self._require_erp()
        if body.client_id not in (None, client_id):
            raise ValidationFailedError("client_id does not match the client", field="client_id")
        try:
            async with self._sessions() as session, session.begin():
                done = await self._for_client_tx(session, who, client_id, body)
        except IntegrityError:
            done = await self._repeat(body.request_key, client_id=client_id)
        return await self._after_commit(done, who)

    async def create_for_company(self, who: Principal, body: RequestCreate) -> RequestCreated:
        """«Создать заявку» из письма компании, у которой нет ни лида, ни карточки клиента (ВХОД-1).

        Карточка клиента находится по ИНН и названию или заводится здесь же (одна компания — одна
        карточка). Согласие на обработку данных отмечает сотрудник: без `body.consent` — 422 по
        полю `consent`; лид заводится сам, его источник следует из способа согласия (письмо,
        звонок). Дальше — обычная заявка клиента: ERP свяжет компанию с карточкой по ИНН.
        """
        await self._require_erp()
        if body.company is None:
            raise ValidationFailedError("choose a client or enter the company", field="company")
        try:
            async with self._sessions() as session, session.begin():
                done = await self._for_company_tx(session, who, body, body.company)
        except IntegrityError:
            done = await self._repeat(body.request_key)
        return await self._after_commit(done, who)

    async def invite_target(self, who: Principal, body: InviteTargetIn) -> InviteTargetOut:
        """Кому и куда уйдёт приглашение, если создать заявку сейчас: тот же путь, что у `create_*`,
        до проверки канала и без сохранения (транзакция откатывается) — окно «Проверка» и сервер не
        считают получателя двумя разными правилами."""
        await self._require_erp()
        # Заглушки: ключ, суть и письмо нужны только форме создания; выборку получателя не меняют
        request = RequestCreate(
            request_key=uuid.uuid4(),
            client_id=body.client_id,
            company=body.company,
            contact=body.contact,
            summary="-",
            letter_file_id=uuid.uuid4(),
            consent=body.consent,
        )
        try:
            async with self._sessions() as session, session.begin():
                if body.lead_id is not None:
                    await self._from_lead_tx(session, who, body.lead_id, request, preview=True)
                elif body.client_id is not None:
                    await self._for_client_tx(session, who, body.client_id, request, preview=True)
                elif body.company is not None:
                    await self._for_company_tx(session, who, request, body.company, preview=True)
                else:
                    raise ValidationFailedError(
                        "choose a client or enter the company", field="client_id"
                    )
        except _InvitePreview as found:
            return found.target
        raise ConflictError("the request already exists", reason=Reason.REQUEST_KEY_REUSED)

    async def _for_company_tx(
        self,
        session: AsyncSession,
        who: Principal,
        body: RequestCreate,
        company: RequestCompanyIn,
        *,
        preview: bool = False,
    ) -> _Done:
        # Parallel submissions of one form: the second waits for the first to commit and sees its
        # request; otherwise it makes its own client card and trips over the first request's key.
        await session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"company_request:{body.request_key}", 0)
                )
            )
        )
        repeat = await _existing(session, body.request_key)
        if repeat is not None:
            return repeat
        client = await _client_of_company(session, company, company.country, who)
        again = await _same_letter_request(session, client, body)
        if again is not None:
            return again
        if client.erp_company_id is None:
            lead = await _latest_lead(session, client.id)
            if lead is None or lead.consent_given_at is None:
                if body.consent is None:
                    # The legal basis is marked by the employee (D-8), the service never invents it.
                    raise ValidationFailedError(
                        "mark the consent of the company contact", field="consent"
                    )
                await _letter_lead(session, client, body, who)
        return await self._for_client_tx(session, who, client.id, body, preview=preview)

    async def _repeat(
        self, key: uuid.UUID, *, lead_id: int | None = None, client_id: int | None = None
    ) -> _Done:
        async with self._sessions() as session:
            done = await _existing(session, key, lead_id=lead_id, client_id=client_id)
        if done is None:
            raise ConflictError("request was not created, retry", reason=Reason.REQUEST_KEY_REUSED)
        return done

    async def _for_client_tx(
        self,
        session: AsyncSession,
        who: Principal,
        client_id: int,
        body: RequestCreate,
        *,
        preview: bool = False,
    ) -> _Done:
        client = await session.get(Client, client_id, with_for_update=True)
        if client is None:
            raise NotFoundError("client not found")
        repeat = await _existing(session, body.request_key, client_id=client.id)
        if repeat is not None:
            return repeat
        again = await _same_letter_request(session, client, body)
        if again is not None:
            return again
        lead = await _latest_lead(session, client.id)
        if client.erp_company_id is None:
            # Клиент ещё не в ERP: задача передаст его — нужно согласие лида (ERP его не
            # выдумывает).
            if lead is None:
                raise ValidationFailedError(
                    "client has no lead with consent",
                    reason=Reason.HANDOFF_NO_CONSENT,
                    field="consent",
                )
            _require_consent(lead)
        contact = await _contact(session, client, lead, body.contact, who)
        if preview:
            raise _InvitePreview(await _invite_target(session, client))
        await _confirmed_invite_channel(session, client, body)
        deal = await _request_row(session, client, lead, contact, body, who)
        await audit.record(
            session,
            who.actor,
            "client.create_request",
            "client",
            client.id,
            after=_audit(deal, lead),
        )
        return _Done(
            RequestCreated(client_id=client.id, deal_id=deal.id, lead_id=lead.id if lead else None)
        )

    async def _require_erp(self) -> None:
        if await self._mode() != BackofficeMode.ERP or self._enqueue is None:
            raise ConflictError("erp connector is not configured", reason=Reason.ERP_NOT_CONFIGURED)

    async def _after_commit(self, done: _Done, who: Principal) -> RequestCreated:
        result = done.result
        if not done.created:
            return result  # повтор с тем же `request_key`: та же заявка, без второй задачи
        try:
            if self._enqueue is None:  # проверено `_require_erp`; на случай гонки с отключением
                raise RuntimeError("erp request queue is not configured")
            await self._enqueue(result.deal_id, result.client_id, who.user_id)
        except Exception as exc:
            logger.exception("erp_request_enqueue_failed", deal_id=result.deal_id)
            await self._mark_failed(result.deal_id, str(exc))
            result = result.model_copy(update={"erp_request_status": "failed"})
        if done.chats:
            await notify_chats(self._on_chats_changed, done.chats)
        return result

    async def _mark_failed(self, deal_id: int, detail: str) -> None:
        async with self._sessions() as session, session.begin():
            deal = await session.get(Deal, deal_id, with_for_update=True)
            if deal is not None:
                deal.erp_request_status, deal.erp_request_error = "failed", "enqueue_failed"
                await audit.record(
                    session,
                    audit.Actor.system(),
                    "deal.erp_request_failed",
                    "deal",
                    deal_id,
                    after={"code": "enqueue_failed", "detail": detail[:500]},
                )

    async def _from_lead_tx(
        self,
        session: AsyncSession,
        who: Principal,
        lead_id: int,
        body: RequestCreate,
        *,
        preview: bool = False,
    ) -> _Done:
        lead = await leads_repo.get_lead(session, lead_id, for_update=True)
        if lead is None or lead.erased_at is not None:
            raise NotFoundError("lead not found")
        repeat = await _existing(session, body.request_key, lead_id=lead.id)
        if repeat is not None:
            return repeat
        if not may_create_request(lead.stage):
            raise InvalidTransitionError(
                f"a request is not created from stage {lead.stage}",
                reason=Reason.REQUEST_NOT_ALLOWED,
            )
        await lead_acting.require(session, lead, who, Action.CREATE_REQUEST)
        _require_consent(lead)
        before = lead_parts.snapshot(lead)
        client = await _client_for(session, lead, body, who)
        # A second press of the form (new `request_key`, same lead, client and text): the first one.
        again = await _same_request(session, lead, client, body)
        if again is not None:
            return again
        contact = await _contact(session, client, lead, body.contact, who)
        if lead.client_id != client.id:
            await _bind_identities(session, lead.id, client.id, who)
            lead.client_id = client.id
            await bus_events.lead_updated(session, lead, who.actor, ["crm_client_id"])
        elif body.contact.use_lead_telegram:
            # The lead is already this company's: the tick still is the employee's statement that
            # verifies the chat.
            await _bind_identities(session, lead.id, client.id, who)
        await _become_customer(session, lead, who)
        if preview:
            raise _InvitePreview(await _invite_target(session, client))
        await _confirmed_invite_channel(session, client, body)
        deal = await _request_row(session, client, lead, contact, body, who)
        await audit.record(
            session, who.actor, "lead.create_request", "lead", lead.id, after=_audit(deal, lead)
        )
        await events.publish(session, "lead.updated", lead_id=lead.id)
        changed = before != lead_parts.snapshot(lead)
        return _Done(
            RequestCreated(client_id=client.id, deal_id=deal.id, lead_id=lead.id),
            chats=await leads_repo.chats_of_lead(session, lead.id) if changed else [],
        )


async def _existing(
    session: AsyncSession,
    key: uuid.UUID,
    *,
    lead_id: int | None = None,
    client_id: int | None = None,
) -> _Done | None:
    """Заявка с этим `request_key` (идемпотентность «Создать заявку»): та же форма — та же заявка;
    ключ чужого лида или клиента — 409 `request_key_reused`."""
    deal = await session.scalar(select(Deal).where(Deal.request_key == key))
    if deal is None:
        return None
    if (lead_id is not None and deal.lead_id != lead_id) or (
        client_id is not None and deal.client_id != client_id
    ):
        raise ConflictError(
            "request_key belongs to another request", reason=Reason.REQUEST_KEY_REUSED
        )
    status = (
        deal.erp_request_status
        if deal.erp_request_status in ("pending", "done", "failed")
        else "pending"
    )
    return _Done(
        RequestCreated(
            client_id=deal.client_id or 0,
            deal_id=deal.id,
            lead_id=deal.lead_id,
            erp_request_status=status,
            created=False,
        )
    )


async def _latest_lead(session: AsyncSession, client_id: int) -> Lead | None:
    return await session.scalar(
        select(Lead)
        .where(Lead.client_id == client_id, Lead.erased_at.is_(None))
        .order_by(Lead.consent_given_at.is_(None), Lead.id.desc())
        .limit(1)
    )


async def _client_for(
    session: AsyncSession, lead: Lead, body: RequestCreate, who: Principal
) -> Client:
    """Клиент заявки: выбранный (автопоиск), клиент лида или новая компания из формы."""
    client_id = body.client_id or (lead.client_id if body.company is None else None)
    if client_id is not None:
        client = await session.get(Client, client_id, with_for_update=True)
        if client is None:
            raise NotFoundError("client not found")
        if body.company is not None and body.company.inn and not client.inn:
            client.inn = body.company.inn.strip()
            await bus_events.client_updated(session, client, who.actor, ["inn"])
        return client
    if body.company is None:
        raise ValidationFailedError("choose a client or enter the company", field="company")
    # One company is one card (ЛП-1): look up by INN, then by normalised name and country first.
    country = body.company.country or country_of_phone(lead.phone_e164)
    return await _client_of_company(session, body.company, country, who)


async def _client_of_company(
    session: AsyncSession, company: RequestCompanyIn, country: str | None, who: Principal
) -> Client:
    """The one card of a company: found by INN, then by the normalised name (and country), else
    created. Shared by the request from a lead and the request from a letter (ВХОД-1)."""
    found = await find_client(session, company.name, company.inn, country)
    if found is not None:
        client = await session.get(Client, found.id, with_for_update=True)
        if client is not None:
            return client
    client = Client(
        name=company.name.strip(),
        inn=(company.inn or "").strip() or None,
        country=country,
        owner_user_id=who.user_id,
    )
    session.add(client)
    await session.flush()
    await bus_events.client_created(session, client, who.actor)
    return client


# Dial codes that point to one country; `+7` is shared by RU and KZ, so it gives no hint.
_DIAL_COUNTRY: Final = (
    ("+998", "UZ"),
    ("+996", "KG"),
    ("+992", "TJ"),
    ("+375", "BY"),
    ("+971", "AE"),
    ("+86", "CN"),
    ("+90", "TR"),
    ("+49", "DE"),
    ("+91", "IN"),
    ("+82", "KR"),
)


def country_of_phone(phone_e164: str | None) -> str | None:
    """Country hint of a lead from its phone's dial code (the form has no country for a client)."""
    for prefix, code in _DIAL_COUNTRY:
        if phone_e164 and phone_e164.startswith(prefix):
            return code
    return None


def normalize_name(name: str) -> str:
    """Company name for an exact comparison: case, quotes, dots and extra spaces do not matter."""
    cleaned = re.sub(r"[\"'«»“”„‟`´.,]", " ", name.casefold().replace("ё", "е"))
    return " ".join(cleaned.split())


async def find_client(
    session: AsyncSession, name: str, inn: str | None, country: str | None = None
) -> Client | None:
    """The existing client of a company: by INN first, then by the exact normalised name (and the
    country when both sides know it). `None` — no such client, a new card is allowed."""
    digits = (inn or "").strip()
    if digits:
        by_inn = await session.scalar(
            select(Client).where(Client.inn == digits).order_by(Client.id).limit(1)
        )
        if by_inn is not None:
            return by_inn
    wanted = normalize_name(name)
    if not wanted:
        return None
    # The first word narrows the scan in SQL; the exact comparison is on the normalised text.
    first = wanted.split()[0]
    candidates = await session.scalars(
        select(Client).where(Client.name.ilike(f"%{first}%")).order_by(Client.id)
    )
    for candidate in candidates:
        if normalize_name(candidate.name) != wanted:
            continue
        # The same name with another INN is another company: never merge on the name alone.
        if digits and candidate.inn and candidate.inn.strip() != digits:
            continue
        if country and candidate.country and candidate.country.upper() != country.upper():
            continue
        return candidate
    return None


async def _same_request(
    session: AsyncSession, lead: Lead, client: Client, body: RequestCreate
) -> _Done | None:
    """A not failed request of this lead for this client with the same text: a repeated press
    returns it instead of making a second one (ЛП-1)."""
    deal = await session.scalar(
        select(Deal)
        .where(
            Deal.lead_id == lead.id,
            Deal.client_id == client.id,
            Deal.request_key.is_not(None),
            Deal.request_summary == body.summary.strip(),
            Deal.erp_request_status.in_(("pending", "done")),
        )
        .order_by(Deal.id)
        .limit(1)
    )
    if deal is None:
        return None
    return _Done(
        RequestCreated(
            client_id=client.id,
            deal_id=deal.id,
            lead_id=lead.id,
            erp_request_status=deal.erp_request_status or "pending",
            created=False,
        )
    )


async def _same_letter_request(
    session: AsyncSession, client: Client, body: RequestCreate
) -> _Done | None:
    """A not failed request of this client made from the same letter file: a second press (a new
    `request_key` after the form was closed) returns it instead of a second request (ВХОД-1)."""
    deal = await session.scalar(
        select(Deal)
        .where(
            Deal.client_id == client.id,
            Deal.request_letter_file_id == body.letter_file_id,
            Deal.request_key.is_not(None),
            Deal.erp_request_status.in_(("pending", "done")),
        )
        .order_by(Deal.id)
        .limit(1)
    )
    if deal is None:
        return None
    return _Done(
        RequestCreated(
            client_id=client.id,
            deal_id=deal.id,
            lead_id=deal.lead_id,
            erp_request_status=deal.erp_request_status or "pending",
            created=False,
        )
    )


async def _letter_lead(
    session: AsyncSession, client: Client, body: RequestCreate, who: Principal
) -> Lead:
    """Лид по письму компании: заявка клиента без лида не может уйти в ERP (передаче нужны лид и
    согласие). Источник лида и основание следуют из отметки сотрудника: письмо или звонок."""
    contact = body.contact
    given = body.consent
    assert given is not None  # noqa: S101 - checked by the caller (422 on `consent`)
    by_letter = given.method == "email"
    owner_id = await lead_acting.creator_as_owner(session, who)
    lead = Lead(
        display_name=((contact.full_name or "").strip() or client.name)[:255],
        language="ru",
        stage=Stage.NEW.value,
        owner_mode=(OwnerMode.HUMAN if owner_id else OwnerMode.PAUSED).value,
        assigned_user_id=owner_id,
        source=(LeadSource.EMAIL if by_letter else LeadSource.PHONE).value,
        phone_e164=_phone(contact.phone),
        email=_email(contact.email),
        company_name=client.name[:255],
        need_summary=body.summary.strip()[:4000],
        client_id=client.id,
    )
    session.add(lead)
    await session.flush()
    await bus_events.lead_created(session, lead, who.actor)
    await _become_customer(session, lead, who)
    await audit.record(
        session,
        who.actor,
        "lead.create",
        "lead",
        lead.id,
        after={
            "source": lead.source,
            "client_id": client.id,
            "basis": "letter" if by_letter else "file",
            "letter_file_id": str(body.letter_file_id),
        },
    )
    # Consent by letter goes the same way as the employee's mark: lead feed note and audit (D-8).
    kind = "письмо, файл" if by_letter else "файл основания"
    basis = f"основание — {kind} {body.letter_file_id}"
    note = f"{given.comment.strip()}; {basis}" if given.comment else basis
    await apply_manual_consent(session, who, lead, given.method, note)
    await events.publish(session, "lead.updated", lead_id=lead.id)
    return lead


async def _become_customer(session: AsyncSession, lead: Lead, who: Principal) -> None:
    """Лид → клиент: менеджер — ответственный за переписку, диалог ведёт бот, активная передача
    закрыта."""
    if lead.stage != Stage.CUSTOMER:
        lead.assigned_user_id = lead.assigned_user_id or await lead_acting.creator_as_owner(
            session, who
        )
        lead.owner_mode = OwnerMode.BOT.value
        lead.snoozed_until = None
        await stages.transition(
            session,
            lead,
            Stage.CUSTOMER,
            TransitionSource.USER,
            reason="request created",
            actor_user_id=who.user_id,
        )
    escalation = await lead_parts.active_escalation(session, lead.id)
    if escalation is not None:
        escalation.status, escalation.resolved_at = "closed", datetime.now(UTC)
        escalation.outcome = "request_created"


async def _request_row(
    session: AsyncSession,
    client: Client,
    lead: Lead | None,
    contact: ClientContact,
    body: RequestCreate,
    who: Principal,
) -> Deal:
    """Заявка CRM: открытая сделка лида без заявки ERP (Q-021) или новая строка."""
    deal = await deals_service.open_deal(session, lead.id) if lead is not None else None
    if deal is None or deal.erp_deal_id is not None or deal.erp_request_status is not None:
        deal = Deal(
            lead_id=lead.id if lead else None,
            client_id=client.id,
            title=f"Заявка: {client.name}"[:255],
            product_key=lead.product_interest[0] if lead and lead.product_interest else None,
            currency=await deals_service.default_currency(session),
            stage="open",
        )
        session.add(deal)
    deal.client_id = client.id
    deal.request_key = body.request_key
    deal.owner_user_id = who.user_id
    deal.request_summary = body.summary.strip()
    deal.request_urgency = body.urgency
    deal.request_letter_file_id = body.letter_file_id
    deal.request_invite = body.invite
    deal.request_contact_id = contact.id
    deal.request_contact_decision = (
        "existing" if body.contact.contact_id is not None else "new_person"
    )
    deal.erp_request_status, deal.erp_request_error = PENDING, None
    await session.flush()
    return deal


class _InvitePreview(Exception):  # noqa: N818 - not an error: the way out of the rolled-back preview
    def __init__(self, target: InviteTargetOut) -> None:
        super().__init__("invite target")
        self.target = target


async def _invite_target(session: AsyncSession, client: Client) -> InviteTargetOut:
    """Получатель приглашения: основной контакт клиента, канал — `requested_channel`."""
    if client.erp_company_id is not None:
        return InviteTargetOut(applies=False)
    primary = await primary_contact(session, client.id)
    reach = await reach_of(session, client, primary)
    channel = requested_channel(primary, reach) if reach.email or reach.telegram else None
    tg_user_id = await contact_telegram(session, primary) if primary is not None else None
    username = (
        await session.scalar(
            select(TelegramIdentity.tg_username).where(TelegramIdentity.tg_user_id == tg_user_id)
        )
        if tg_user_id is not None
        else None
    )
    return InviteTargetOut(
        name=primary.full_name if primary is not None else None,
        email=((primary.email or "").strip() or None) if primary is not None else None,
        telegram=f"@{username}" if username else None,
        channel=channel,
    )


async def _confirmed_invite_channel(
    session: AsyncSession, client: Client, body: RequestCreate
) -> None:
    """Шаг «Проверка» показал, куда уйдёт приглашение (`_invite_target`). Если к созданию канал стал
    другим — заявка не создаётся: уйти должно то, что подтверждено."""
    if client.erp_company_id is not None or not body.invite or body.invite_channel is None:
        return
    actual = (await _invite_target(session, client)).channel
    if actual != body.invite_channel:
        # Прежняя причина; `current_channel` — канал сейчас (поля нет, если адреса нет)
        raise ConflictError(
            "the invitation channel has changed",
            reason=Reason.CONTACT_CHANNEL_REQUIRED,
            current_channel=actual,
        )


def _audit(deal: Deal, lead: Lead | None) -> dict[str, object]:
    return {
        "deal_id": deal.id,
        "client_id": deal.client_id,
        "lead_id": lead.id if lead else None,
        "urgency": deal.request_urgency,
        "letter_file": deal.request_letter_file_id is not None,
        "erp_request": PENDING,
    }
