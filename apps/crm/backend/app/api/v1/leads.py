"""REST по лидам (SPEC §10.1): список, карточка, переписка, входящие, действия, решения.

Реестр (список, очередь, карточка, решения, действия над лидом) — только `leads:*` (раздел
`crm.leads`). Переписка (сообщения, заметки, ответ, подсказка, заметка) — `leads:*` или `chats:*`
с объектной проверкой диалога (B-D18-1, `app/api/dialog_access.py`).
"""

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Path, Query
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ContainerDep, require
from app.api.dialog_access import dialog
from app.container import Container
from app.domain.backoffice import may_close_locally
from app.domain.client_requests import platform_status
from app.domain.close_reasons import CloseReason, LostReason, find_by_code, lead_choices
from app.domain.company_conversation import is_company_conversation
from app.domain.errors import NotFoundError
from app.domain.lead_acting import manager_joined_goes
from app.domain.reply_channel import ReplyVia
from app.domain.stages import lead_number
from app.domain.text import staff_name
from app.models.clients import Client
from app.models.leads import Lead, Message
from app.models.qualification import Escalation
from app.repositories import cabinet_chat as cabinet_repo
from app.repositories import crm, lead_status, lead_views, service_requests
from app.repositories import decisions as repo
from app.repositories import inbound_mail as inbound_mail_repo
from app.repositories import leads as leads_repo
from app.schemas.close_reasons import LocalizedName, name_of, option_of
from app.schemas.decisions import (
    DecisionsResponse,
    QualifierRunItem,
    TransitionItem,
    qualifier_summary,
)
from app.schemas.leads import (
    ActionResult,
    Assign,
    AssistOut,
    AssistRequest,
    BotLinkOut,
    Close,
    CloseOptions,
    ContactDuplicate,
    ContactsResult,
    Discard,
    EscalationOut,
    HandedLeadList,
    HandedLeadOut,
    HandedPartnerOut,
    HandOver,
    HandToPartner,
    InboxResponse,
    LeadContactsPatch,
    LeadDetail,
    LeadLetterOut,
    LeadMyAccess,
    LeadOriginOut,
    LeadOut,
    LeadPage,
    LeadViewCounts,
    MessageContextOut,
    MessageOut,
    NoteCreate,
    NoteOut,
    PhoneRequestOut,
    Reply,
    ReturnToBot,
    Snooze,
    TeamMember,
)
from app.schemas.notices import NoticeOut
from app.security.principal import Principal
from app.services import (
    bounces,
    handoff_notes,
    lead_acting,
    lead_email_reply,
    phone_request,
    request_contacts,
    web_lead_sla,
)
from app.services import deals as deals_service
from app.services import team as team_service
from app.services.bounces import undeliverable_out
from app.services.lead_thread import page as lead_page
from app.services.leads import LANGUAGES

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/api/v1", tags=["leads"])

Reader = Annotated[Principal, Depends(require("leads", "read"))]
Taker = Annotated[Principal, Depends(require("leads", "take"))]
Worker = Annotated[Principal, Depends(require("leads", "work"))]
# Первая линия (D17G-1): разобрать лида и передать менеджеру с запиской, не забирая.
Triager = Annotated[Principal, Depends(require("leads", "triage"))]
# Переписка диалога: реестр или участник/зона (B-D18-1).
DialogReader = Annotated[Principal, Depends(dialog("read"))]
DialogReplier = Annotated[Principal, Depends(dialog("reply"))]
DialogAssister = Annotated[Principal, Depends(dialog("assist"))]
DialogNoter = Annotated[Principal, Depends(dialog("note"))]


def escalation_out(
    e: Escalation | None, names: dict[int, str] | None = None
) -> EscalationOut | None:
    if e is None:
        return None
    return EscalationOut(
        id=e.id,
        priority=e.priority,
        status=e.status,
        reason_codes=list(e.reason_codes or []),
        reason_text=e.reason_text,
        recommendation=e.recommendation,
        taken_by_user_id=e.taken_by_user_id,
        taken_at=e.taken_at,
        sla_due_at=e.sla_due_at,
        snoozed_until=e.snoozed_until,
        created_at=e.created_at,
        handed_by_user_id=e.handed_by_user_id,
        handed_by_user_name=(names or {}).get(e.handed_by_user_id)
        if e.handed_by_user_id is not None
        else None,
        request_type=e.request_type,
    )


def _handed_by(escalations: dict[int, Escalation]) -> list[int | None]:
    return [e.handed_by_user_id for e in escalations.values()]


def _platform_status(lead: Lead, escalation: Escalation | None) -> str:
    asks_price, sla_overdue = lead_status.escalation_flags(escalation)
    return platform_status(
        lead.stage,
        asks_price=asks_price,
        sla_overdue=sla_overdue,
        discarded_kind=lead.discarded_kind,
    ).value


def handed_partner_out(lead: Lead) -> HandedPartnerOut | None:
    if lead.discarded_kind != "handed_partner" or lead.handed_partner_company_id is None:
        return None
    return HandedPartnerOut(
        company_id=lead.handed_partner_company_id,
        name=lead.handed_partner_name or "",
        comment=lead.handed_partner_comment,
    )


def _origin_out(lead: Lead) -> LeadOriginOut | None:
    if not (lead.source_form or lead.source_page or lead.source_referrer or lead.source_utm):
        return None
    return LeadOriginOut(
        form=lead.source_form,
        page=lead.source_page,
        referrer=lead.source_referrer,
        utm=lead.source_utm,
        landing_language=lead.source_lang,
    )


def company_of(lead: Lead) -> str | None:
    """Компания лида: колонка, а если пуста — то, что назвал клиент боту (PL-1, G4)."""
    if lead.company_name:
        return lead.company_name
    raw = (lead.qualification or {}).get("company")
    return raw.strip() or None if isinstance(raw, str) else None


def _lost_names(lost: LostReason | None, reasons: Sequence[CloseReason]) -> LocalizedName | None:
    """Подписи значения по коду записи; нет кода или значения в справочнике — пусто."""
    found = find_by_code(lost.code, reasons) if lost is not None else None
    return name_of(found) if found is not None else None


def lead_out(
    lead: Lead,
    escalation: Escalation | None,
    names: dict[int, str] | None = None,
    reply_channel: str | None = None,
    identities: crm.IdentityFlags | None = None,
    via: ReplyVia | None = None,
    bot_channel: bool | None = None,
    test_clients: frozenset[int] = frozenset(),
    lost_reason: LostReason | None = None,
    reasons: Sequence[CloseReason] = (),
    can_take: bool = False,
    can_hand_over: bool = False,
    can_create_request: bool = False,
    take_notice: str | None = None,
    take_asks_phone: bool = False,
) -> LeadOut:
    owner = lead.assigned_user_id
    tg = identities or crm.IdentityFlags()
    return LeadOut(
        id=lead.id,
        display_name=lead.display_name,
        language=lead.language,
        stage=lead.stage,
        score=lead.score,
        owner_mode=lead.owner_mode,
        assigned_user_id=owner,
        assigned_user_name=(names or {}).get(owner) if owner is not None else None,
        client_id=lead.client_id,
        is_test=lead.client_id in test_clients,
        lost_reason=lost_reason.text if lost_reason is not None else None,
        lost_reason_code=lost_reason.code if lost_reason is not None else None,
        lost_reason_names=_lost_names(lost_reason, reasons),
        discarded_kind=None
        if lead.discarded_kind in ("partner", "handed_partner")
        else lead.discarded_kind,
        unread=_unread(lead),
        need_summary=lead.need_summary,
        product_interest=list(lead.product_interest or []),
        last_lead_msg_at=lead.last_lead_msg_at,
        created_at=lead.created_at,
        escalation=escalation_out(escalation, names),
        source=lead.source,
        platform_status=_platform_status(lead, escalation),
        reply_channel=reply_channel,
        reply_via=via.channel if via is not None else None,
        reply_blocked=via.blocked if via is not None else None,
        can_return_to_bot=bot_channel,
        company_name=company_of(lead),
        has_phone=bool(lead.phone_e164) or tg.phone,
        has_email=bool(lead.email),
        has_telegram=tg.telegram,
        can_take=can_take,
        can_hand_over=can_hand_over,
        can_create_request=can_create_request,
        take_notice=take_notice,
        take_asks_phone=take_asks_phone,
    )


async def _take_effects(
    container: ContainerDep,
    session: AsyncSession,
    rows: Sequence[Lead],
    can_take: set[int],
    who: Principal,
) -> dict[int, tuple[str | None, bool]]:
    """OUT-A1: what the client gets after a row's «Взять» — the line «Клиенту уйдёт: …» and the
    automatic phone request — by the rules of the take itself (`manager_joined_goes`,
    `phone_request.auto_ask_expected`); the screen only shows them."""
    takeable = [lead for lead in rows if lead.id in can_take]
    if not takeable:
        return {}
    cfg = await container.settings_service.get()
    bot_ready = await container.telegram_bot() is not None
    vias = await cabinet_repo.reply_vias(session, takeable)
    effects: dict[int, tuple[str | None, bool]] = {}
    for lead in takeable:
        channel = vias[lead.id].channel
        notice: str | None = None
        if manager_joined_goes(lead.owner_mode, channel, lead.discarded_kind):
            language = LANGUAGES.get(lead.language, "ru")
            notice = cfg.texts.manager_joined.get(
                language, manager=staff_name(who.full_name, language)
            )
        asks = await phone_request.auto_ask_expected(
            session, lead, channel, cfg.bot.phone_auto_requests, bot_ready=bot_ready
        )
        effects[lead.id] = (notice, asks)
    return effects


async def _existing_lead(session: AsyncSession, lead_id: int) -> Lead:
    """404 для несуществующего или обезличенного лида, а не пустой список."""
    lead = await leads_repo.get_lead(session, lead_id)
    if lead is None or lead.erased_at is not None:
        raise NotFoundError("lead not found")
    return lead


def _unread(lead: Lead) -> bool:
    mine = lead.owner_mode == "human" or is_company_conversation(
        lead.owner_mode, lead.assigned_user_id, lead.client_id, lead.qualification
    )
    if not mine or lead.last_lead_msg_at is None:
        return False
    return lead.last_human_msg_at is None or lead.last_lead_msg_at > lead.last_human_msg_at


# Ключи вложения, которые уходят клиентам API (D1-8, B-014): ключ хранилища (`storage_key`) не
# входит — файл отдаёт только маршрут вложения с проверкой доступа к лиду.
_ATTACHMENT_FIELDS = ("kind", "name", "mime", "size", "stored", "too_large", "note")


def attachment_out(item: object) -> dict[str, object]:
    """Вложение без адреса в хранилище: имя, тип, размер и признак «файл сохранён»."""
    if not isinstance(item, dict):
        return {}
    return {key: item[key] for key in _ATTACHMENT_FIELDS if key in item}


def message_out(m: Message) -> MessageOut:
    meta = dict(m.meta or {})
    return MessageOut(
        id=m.id,
        role=m.role,
        text=m.text,
        channel=str(meta.get("channel") or "telegram"),
        context=_context(meta.get("context")),
        author_name=meta.get("author_name") if isinstance(meta.get("author_name"), str) else None,
        attachments=[attachment_out(a) for a in m.attachments or []],
        sent_by_user_id=m.sent_by_user_id,
        created_at=m.created_at,
        meta=dict(m.meta or {}),
    )


def _context(raw: object) -> MessageContextOut | None:
    """Метка документа из `meta.context` сообщения кабинета; испорченная — без метки."""
    try:
        return MessageContextOut.model_validate(raw) if isinstance(raw, dict) else None
    except ValidationError:
        return None


@router.get("/leads", response_model=LeadPage)
async def list_leads(
    who: Reader,
    container: ContainerDep,
    stage: str | None = None,
    owner: str | None = Query(default=None, pattern=r"^(me|none|\d+)$"),
    min_score: Annotated[int | None, Query(ge=0, le=100)] = None,
    language: str | None = Query(default=None, pattern="^(ru|uz|en)$"),
    q: Annotated[str | None, Query(max_length=100)] = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    sort: str = Query(default="last_message", pattern="^(last_message|score|created)$"),
    order: Annotated[
        str,
        Query(
            pattern="^(asc|desc)$",
            description="Направление `sort`: по умолчанию `desc` (новые и сильные сверху)",
        ),
    ] = "desc",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    platform_status: Annotated[
        str | None,
        Query(
            pattern=r"^(new|dialog|wants_quote|no_answer|client|lost|handed_partner)(,(new|dialog|wants_quote|no_answer|client|lost|handed_partner))*$",
            description="Статус лида для Платформы (CRM-02), через запятую",
        ),
    ] = None,
    overdue: Annotated[
        bool | None, Query(description="Просроченные: открытая передача с истёкшим SLA ответа")
    ] = None,
    source: Annotated[
        str | None,
        Query(
            pattern=r"^[a-z][a-z_]{0,15}(,[a-z][a-z_]{0,15})*$",
            description="Канал лида (источник), через запятую",
        ),
    ] = None,
    view: Annotated[
        lead_views.LeadView | None,
        Query(
            description=(
                "Вид списка (LID-1), одно правило и для списка, и для `/leads/view-counts`: "
                "`waiting` ждут ответа, `mine` мои открытые, `unassigned` без ответственного, "
                "`overdue` ждут и просрочен срок ответа, `all` открытые, `closed` закрытые, "
                "`team` лиды людей из зон, которые держит вызывающий (LID-4)"
            )
        ),
    ] = None,
) -> LeadPage:
    flt = crm.LeadFilter(
        stage,
        owner,
        min_score,
        language,
        q,
        created_from,
        created_to,
        platform_status,
        overdue,
        source,
        view,
    )
    async with container.session_factory() as session:
        rows, total = await crm.list_leads(
            session, flt, who.user_id, limit, offset, sort, order == "asc"
        )
        escalations = await crm.active_escalations(session, [r.id for r in rows])
        names = await crm.user_names(session, rows, _handed_by(escalations))
        flags = await crm.identity_flags(session, [r.id for r in rows])
        tests = await crm.test_client_ids(session, rows)
        lost = await deals_service.lead_lost_reasons(session, rows)
        access = await lead_acting.row_access(session, rows, who, escalations)
        can_take = {i for i, a in access.items() if a.take}
        effects = await _take_effects(container, session, rows, can_take, who)
    reasons = await container.close_reasons.get() if lost else []
    return LeadPage(
        items=[
            lead_out(
                r,
                escalations.get(r.id),
                names,
                None,
                flags.get(r.id),
                test_clients=tests,
                lost_reason=lost.get(r.id),
                reasons=reasons,
                can_take=r.id in can_take,
                can_hand_over=access[r.id].hand_over,
                can_create_request=access[r.id].create_request,
                take_notice=effects.get(r.id, (None, False))[0],
                take_asks_phone=effects.get(r.id, (None, False))[1],
            )
            for r in rows
        ],
        total=total,
    )


@router.get("/partners/{company_id}/leads", response_model=HandedLeadList)
async def partner_leads(
    company_id: Annotated[int, Path(gt=0)], _: Reader, container: ContainerDep
) -> HandedLeadList:
    """Leads handed to the partner company of ERP (LEAD-CLOSE-2): history of its card."""
    async with container.session_factory() as session:
        rows = await lead_views.handed_to_partner(session, company_id)
    return HandedLeadList(
        items=[
            HandedLeadOut(
                lead_id=lead.id,
                name=lead.display_name or lead.company_name or lead_number(lead.id),
                handed_at=at,
                comment=lead.handed_partner_comment,
            )
            for lead, at in rows
        ]
    )


@router.get("/leads/view-counts", response_model=LeadViewCounts)
async def view_counts(who: Reader, container: ContainerDep) -> LeadViewCounts:
    """Числа видов списка одним запросом (LID-1); «Мои» — лиды вызывающего, «Команда» (LID-4) —
    `null`, если он не держит зону."""
    async with container.session_factory() as session:
        return LeadViewCounts(**await lead_views.counts(session, who.user_id))


@router.get("/inbox", response_model=InboxResponse)
async def inbox(
    who: Reader,
    container: ContainerDep,
    on_behalf_of: Annotated[int | None, Query(gt=0)] = None,
) -> InboxResponse:
    """Очередь работы с запиской передачи (CRM-06). Читает любой с `leads:read` (D1-1: директор
    видит «Ждут ответа» только для просмотра); забрать и ответить — права `leads:take`/`reply`.

    `on_behalf_of` — очередь замещаемого коллеги (W15-H6): только пока сегодня идёт период, где
    вызывающий назначен заместителем (иначе 403 `not_a_deputy`). Ответ — «мои» лиды замещаемого и
    общие эскалации; список «без ответственного» пуст: его заместитель и так видит в своей очереди.
    Права на сами объекты — свои, расширения нет."""
    if on_behalf_of is not None:
        await container.staff_deputy.require_covering(who.user_id, on_behalf_of)
    async with container.session_factory() as session:
        escalated, mine, unassigned = await crm.inbox(session, on_behalf_of or who.user_id)
        if on_behalf_of is not None:
            unassigned = []
        ids = [lead.id for lead in (*escalated, *mine, *unassigned)]
        escalations = await crm.active_escalations(session, ids)
        names = await crm.user_names(
            session, [*escalated, *mine, *unassigned], _handed_by(escalations)
        )
        notes = await handoff_notes.notes(session, [*escalated, *mine, *unassigned], escalations)
        channels = await cabinet_repo.last_inbound_channels(session, ids)
        vias = await cabinet_repo.reply_vias(session, [*escalated, *mine, *unassigned])
        bot_leads = await cabinet_repo.bot_channel_leads(session, ids)
        flags = await crm.identity_flags(session, ids)
        tests = await crm.test_client_ids(session, [*escalated, *mine, *unassigned])
        access = await lead_acting.row_access(
            session, [*escalated, *mine, *unassigned], who, escalations
        )
        can_take = {i for i, a in access.items() if a.take}
        effects = await _take_effects(
            container, session, [*escalated, *mine, *unassigned], can_take, who
        )

    def out(rows: list[Lead]) -> list[LeadOut]:
        return [
            lead_out(
                r,
                escalations.get(r.id),
                names,
                channels.get(r.id),
                flags.get(r.id),
                vias.get(r.id),
                r.id in bot_leads,
                tests,
                can_take=r.id in can_take,
                can_hand_over=access[r.id].hand_over,
                can_create_request=access[r.id].create_request,
                take_notice=effects.get(r.id, (None, False))[0],
                take_asks_phone=effects.get(r.id, (None, False))[1],
            ).model_copy(update={"handoff_note": notes.get(r.id)})
            for r in rows
        ]

    ranked = sorted(
        escalated,
        key=lambda lead: crm.PRIORITY_RANK.get(
            escalations[lead.id].priority if lead.id in escalations else "info", 3
        ),
    )
    return InboxResponse(escalations=out(ranked), mine=out(mine), unassigned=out(unassigned))


@router.get("/leads/handover_targets", response_model=list[TeamMember])
async def handover_targets(_: Triager, container: ContainerDep) -> list[TeamMember]:
    """Кому передать лида (D17G-1): активные сотрудники с работой с клиентом (`crm.leads: full`)."""
    async with container.session_factory() as session:
        return await team_service.lead_workers(session)


@router.get("/leads/close_options", response_model=CloseOptions)
async def close_options(_: Worker, container: ContainerDep) -> CloseOptions:
    """Причины отказа и режим итога — для окна «Закрыть» (LH-1); право — как у закрытия."""
    mode = await container.backoffice_mode()
    choices = lead_choices(await container.close_reasons.get())
    return CloseOptions(
        reasons=[option_of(r) for r in choices],
        lost_reasons=[r.name_ru for r in choices],
        won_by_erp=not may_close_locally(mode, "won"),
    )


async def _client_notices(
    container: ContainerDep,
    session: AsyncSession,
    lead: Lead,
    who: Principal,
    via: ReplyVia,
    access: LeadMyAccess,
) -> None:
    """OUT-A1: what the client receives after «Взять» and «Вернуть боту», shown before the click."""
    cfg = await container.settings_service.get()
    language = LANGUAGES.get(lead.language, "ru")
    chat = via.channel in ("telegram", "cabinet")
    # The same rule as the take itself; the first reply takes a free lead too, so it shows the line.
    if (access.take or access.reply) and manager_joined_goes(
        lead.owner_mode, via.channel, lead.discarded_kind
    ):
        name = staff_name(who.full_name, language)
        access.take_notice = cfg.texts.manager_joined.get(language, manager=name)
    if access.take and await phone_request.auto_ask_expected(
        session,
        lead,
        via.channel,
        cfg.bot.phone_auto_requests,
        bot_ready=await container.telegram_bot() is not None,
    ):
        access.take_asks_phone = True
    if lead.owner_mode == "human" and chat:
        access.return_notice = cfg.texts.returned_to_bot.get(language, company=cfg.operator.name)


@router.get("/leads/{lead_id}", response_model=LeadDetail)
async def get_lead(lead_id: int, who: Reader, container: ContainerDep) -> LeadDetail:
    async with container.session_factory() as session:
        lead = await leads_repo.get_lead(session, lead_id)
        if lead is None or lead.erased_at is not None:
            raise NotFoundError("lead not found")
        escalation = (await crm.active_escalations(session, [lead_id])).get(lead_id)
        username = await crm.tg_username(session, lead_id)
        phone = await crm.tg_phone(session, lead_id)
        client_phone = await crm.client_primary_phone(session, lead.client_id)
        names = await crm.user_names(
            session, [lead], [escalation.handed_by_user_id] if escalation else []
        )
        request_id = await service_requests.open_request_id(session, lead)
        client = await session.get(Client, lead.client_id) if lead.client_id is not None else None
        erp_company_id = client.erp_company_id if client is not None else None
        person = (
            await request_contacts.lead_person_contact(session, client, lead)
            if client is not None
            else None
        )
        confirmation = await container.client_notice_service.latest(
            session, lead_id, "web_confirmation"
        )
        invitation = (
            await container.portal_invites.current(session, client.id)
            if client is not None
            else None
        )
        reply_channel = await cabinet_repo.last_inbound_channel(session, lead_id)
        via = (await cabinet_repo.reply_vias(session, [lead]))[lead_id]
        bot_channel = lead_id in await cabinet_repo.bot_channel_leads(session, [lead_id])
        reply_cc: list[str] = []
        if via.channel == "email":
            own = await container.mail_service.own_addresses()
            reply_cc = (await lead_email_reply.copy_of(session, lead_id, lead.email or "", own))[0]
        undeliverable = undeliverable_out(
            (await bounces.states(session, [lead.email])).get((lead.email or "").lower())
        )
        flags = await crm.identity_flags(session, [lead_id])
        tests = await crm.test_client_ids(session, [lead])
        access = await lead_acting.my_access(session, lead, who)
        await _client_notices(container, session, lead, who, via, access)
        lost = (await deals_service.lead_lost_reasons(session, [lead])).get(lead_id)
        letter = await inbound_mail_repo.letter_of_lead(session, lead_id)
        phone_asked_at = await phone_request.requested_at(session, lead_id)
    base = lead_out(
        lead,
        escalation,
        names,
        reply_channel,
        flags.get(lead_id),
        via,
        bot_channel,
        tests,
        lost,
        await container.close_reasons.get() if lost is not None else [],
    )
    mode = await container.backoffice_mode()
    now = datetime.now(UTC)
    waiting = web_lead_sla.awaiting(lead.first_response_due_at, lead.assigned_user_id)
    return LeadDetail(
        **base.model_dump(),
        qualification=dict(lead.qualification or {}),
        consent_given_at=lead.consent_given_at,
        consent_method=lead.consent_method,
        tg_username=username,
        phone_e164=lead.phone_e164 or phone,
        email=lead.email,
        client_phone_e164=client_phone,
        reply_to="telegram" if lead.reply_to == "telegram" else "email" if lead.reply_to else None,
        phone_requested_at=phone_asked_at,
        client_contact_id=person.id if person is not None else None,
        notes_count=lead.notes_count,
        snoozed_until=lead.snoozed_until,
        open_service_request_id=request_id,
        backoffice_mode=mode.value,
        erp_company_id=erp_company_id,
        # Заявка, созданная передачей этого лида, а не последняя сделка лида (D-10).
        erp_deal_id=lead.erp_request_id,
        client_in_erp=erp_company_id is not None,
        client_handoff_status=client.erp_handoff_status if client is not None else None,
        client_handoff_error=client.erp_handoff_error if client is not None else None,
        first_response_due_at=lead.first_response_due_at if waiting else None,
        first_response_overdue=web_lead_sla.overdue(
            lead.first_response_due_at, lead.assigned_user_id, now
        ),
        origin=_origin_out(lead),
        partner_application_id=lead.partner_application_id,
        handed_to_partner=handed_partner_out(lead),
        duplicate_of_lead_id=lead.duplicate_of_lead_id,
        reply_cc=reply_cc,
        letter=LeadLetterOut(inbound_mail_id=letter.id, subject=letter.subject)
        if letter is not None
        else None,
        confirmation=NoticeOut.model_validate(confirmation, from_attributes=True)
        if confirmation is not None
        else None,
        invitation=invitation,
        email_undeliverable=undeliverable,
        my_access=access,
    )


@router.get("/leads/{lead_id}/messages", response_model=list[MessageOut])
async def lead_messages(
    lead_id: int,
    _: DialogReader,
    container: ContainerDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    before_id: int | None = None,
) -> list[MessageOut]:
    """Переписка лида, старые выше: сообщения каналов и все входящие письма, привязанные к лиду
    (CONV-1). Письмо — элемент `channel=email` с `meta.letter` (тема, отправитель, копия, свёрнутая
    цитата) и номером `2000000000 + id письма`; текст письма берётся из входящей почты, а не
    копируется в сообщения. Письма и сообщения стоят в одном порядке по дате: страница несёт письма
    своего окна дат, `before_id` — номер самого раннего сообщения страницы выше."""
    async with container.session_factory() as session:
        await _existing_lead(session, lead_id)
        return await lead_page(session, lead_id, limit, before_id, message_out)


@router.post("/leads/{lead_id}/messages", response_model=ActionResult)
async def reply(
    lead_id: int, body: Reply, who: DialogReplier, container: ContainerDep
) -> ActionResult:
    """Ответ менеджера: канал выбирает CRM (`reply_via` карточки): Telegram, кабинет или письмо с
    почты компании. Отказы 409 `details.reason`: `no_reply_channel` (отвечать некуда,
    `details.blocked` — причина), `no_consent` (Telegram есть, согласия нет), `smtp_not_configured`
    (письмо, почта не подключена), `take_first`, `delivery_unconfirmed`, `reply_channel_changed`
    (канал, показанный экраном `via`, уже другой)."""
    message_id = await container.lead_service.reply(
        who,
        lead_id,
        body.text or "",
        client_message_id=body.client_message_id,
        body=body.body.model_dump(exclude_none=True) if body.body else None,
        cc=body.cc,
        via=body.via,
        signature_set=body.signature_set,
        # the reply that takes a free lead asks for the phone as «Взять» does (one rule)
        on_taken=lambda: _ask_phone_in_background(container, who, lead_id),
    )
    return ActionResult(id=message_id)


@router.post("/leads/{lead_id}/assist", response_model=AssistOut)
async def assist(
    lead_id: int, body: AssistRequest, who: DialogAssister, container: ContainerDep
) -> AssistOut:
    """ИИ-помощь менеджеру (Q-019): текст для поля ответа; клиенту ничего не отправляется."""
    result = await container.assist_service.assist(who, lead_id, body.mode, body.text)
    return AssistOut(text=result.text, cost_usd=result.cost_usd, notice=result.notice)


@router.get("/leads/{lead_id}/notes", response_model=list[NoteOut])
async def lead_notes(lead_id: int, _: DialogReader, container: ContainerDep) -> list[NoteOut]:
    async with container.session_factory() as session:
        await _existing_lead(session, lead_id)
        rows = await crm.notes(session, lead_id)
    return [
        NoteOut(
            id=n.id,
            user_id=n.user_id,
            text=n.text,
            visible_to_bot=n.visible_to_bot,
            created_at=n.created_at,
        )
        for n in rows
    ]


_BACKGROUND: set[asyncio.Task[None]] = set()


async def _ask_phone(container: Container, who: Principal, lead_id: int) -> None:
    try:
        await container.phone_request_service.request_phone(who, lead_id, automatic=True)
    except Exception as exc:  # noqa: BLE001 - просьба о номере никого не блокирует: нет канала — молча дальше
        logger.info("take_phone_request_skipped", lead_id=lead_id, error=type(exc).__name__)


async def drain_background() -> None:
    """Дождаться фоновых просьб о номере своего цикла: останов идёт до `engine.dispose()`.

    Иначе задача берёт сессию из уже убранного пула, и соединение остаётся открытым до сборщика
    мусора (ResourceWarning в случайном соседнем тесте)."""
    loop = asyncio.get_running_loop()
    own = [task for task in _BACKGROUND if task.get_loop() is loop]
    if own:
        await asyncio.gather(*own, return_exceptions=True)


def _ask_phone_in_background(container: Container, who: Principal, lead_id: int) -> None:
    """«Взять» без номера просит его само (КАН-4), но ответ «Взять» не ждёт ни бота, ни почты."""
    task = asyncio.create_task(_ask_phone(container, who, lead_id))
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


@router.post("/leads/{lead_id}/actions/take", response_model=ActionResult)
async def take(lead_id: int, who: Taker, container: ContainerDep) -> ActionResult:
    await container.lead_service.take(who, lead_id)
    _ask_phone_in_background(container, who, lead_id)
    return ActionResult()


@router.post("/leads/{lead_id}/actions/request_phone", response_model=PhoneRequestOut)
async def request_phone(lead_id: int, who: Worker, container: ContainerDep) -> PhoneRequestOut:
    """«Запросить номер» (КАН-4): просьба тем каналом, что выбрал клиент (бот или письмо). Номер уже
    есть или просили недавно — `sent=false` с причиной; просить некуда — 409 `no_reply_channel`."""
    result = await container.phone_request_service.request_phone(who, lead_id)
    reason = (
        None if result.reason in ("limit", "automatic_email") else result.reason
    )  # только у «Взять»
    return PhoneRequestOut(sent=result.sent, channel=result.channel, reason=reason)


@router.post("/leads/{lead_id}/bot_link", response_model=BotLinkOut)
async def bot_link(lead_id: int, who: Worker, container: ContainerDep) -> BotLinkOut:
    """«Скопировать ссылку на бота» (КАН-5): подписанная ссылка `lead_…` на 14 дней для лида без
    Telegram; 409 `no_bot_channel` — бот не настроен. Выдача пишется в журнал без самой ссылки."""
    return BotLinkOut(url=await container.phone_request_service.bot_link(who, lead_id))


@router.post("/leads/{lead_id}/actions/hand_over", response_model=ActionResult)
async def hand_over(
    lead_id: int, body: HandOver, who: Triager, container: ContainerDep
) -> ActionResult:
    """«Передать менеджеру» с запиской (D17G-1): лид у ответственного, клиенту ничего не уходит.
    Лида ведёт сотрудник — 409 `lead_taken`; адресат не ведёт лидов — 422 `inactive_colleague`."""
    await container.lead_service.hand_over(who, lead_id, body.user_id, body.note, body.request_type)
    return ActionResult()


@router.post("/leads/{lead_id}/actions/acknowledge", response_model=ActionResult)
async def acknowledge(lead_id: int, who: Taker, container: ContainerDep) -> ActionResult:
    """«Принято к сведению»: закрыть информационную передачу, лид остаётся у бота."""
    await container.lead_service.acknowledge(who, lead_id)
    return ActionResult()


@router.post("/leads/{lead_id}/actions/return_to_bot", response_model=ActionResult)
async def return_to_bot(
    lead_id: int, body: ReturnToBot, who: Worker, container: ContainerDep
) -> ActionResult:
    await container.lead_service.return_to_bot(who, lead_id, body.note)
    return ActionResult()


@router.post("/leads/{lead_id}/actions/snooze", response_model=ActionResult)
async def snooze(lead_id: int, body: Snooze, who: Worker, container: ContainerDep) -> ActionResult:
    await container.lead_service.snooze(who, lead_id, body.until)
    return ActionResult()


@router.post("/leads/{lead_id}/actions/unsnooze", response_model=ActionResult)
async def unsnooze(lead_id: int, who: Worker, container: ContainerDep) -> ActionResult:
    """«Вернуть из отложенных»: передача снова открыта, срок реакции — заново."""
    await container.lead_service.unsnooze(who, lead_id)
    return ActionResult()


@router.post("/leads/{lead_id}/actions/close_won", response_model=ActionResult)
async def close_won(
    lead_id: int, body: Close, who: Worker, container: ContainerDep
) -> ActionResult:
    """«Сделка заключена». С коннектором ERP — 409 `won_decided_by_erp` (ADR-0022): итог придёт
    событием `deal.won`, закрыть лид можно только отказом."""
    await container.lead_service.close(
        who, lead_id, "won", body.reason, amount=body.amount, lost_reason=body.lost_reason
    )
    return ActionResult()


@router.post("/leads/{lead_id}/actions/close_lost", response_model=ActionResult)
async def close_lost(
    lead_id: int, body: Close, who: Worker, container: ContainerDep
) -> ActionResult:
    await container.lead_service.close(
        who, lead_id, "lost", body.reason, amount=body.amount, lost_reason=body.lost_reason
    )
    return ActionResult()


@router.post("/leads/{lead_id}/actions/new_deal", response_model=ActionResult)
async def new_deal(lead_id: int, who: Worker, container: ContainerDep) -> ActionResult:
    await container.lead_service.new_deal(who, lead_id)
    return ActionResult()


@router.post("/leads/{lead_id}/actions/assign", response_model=ActionResult)
async def assign(lead_id: int, body: Assign, who: Worker, container: ContainerDep) -> ActionResult:
    await container.lead_service.assign(who, lead_id, body.user_id)
    return ActionResult()


@router.post("/leads/{lead_id}/actions/hand_to_partner", response_model=ActionResult)
async def hand_to_partner(
    lead_id: int, body: HandToPartner, who: Worker, container: ContainerDep
) -> ActionResult:
    """«Передан партнёру» (LEAD-CLOSE-2): лид отдан партнёру ERP и закрыт исходом, который не
    считается ни выигрышем, ни отказом. Клиенту и партнёру ничего не отправляется."""
    await container.lead_service.hand_to_partner(
        who, lead_id, body.partner_company_id, body.partner_name, body.comment
    )
    return ActionResult()


@router.post("/leads/{lead_id}/actions/discard", response_model=ActionResult)
async def discard(
    lead_id: int, body: Discard, who: Worker, container: ContainerDep
) -> ActionResult:
    """«Спам», «Тест», «Дубль» (LH-1): лид закрыт отказом и скрыт из активных списков; «тест»
    ещё и обезличен, «дубль» ссылается на оставшийся лид (`duplicate_of`)."""
    await container.lead_service.discard(who, lead_id, body.kind, body.duplicate_of)
    return ActionResult()


@router.patch("/leads/{lead_id}", response_model=ContactsResult)
async def update_contacts(
    lead_id: int, body: LeadContactsPatch, who: Worker, container: ContainerDep
) -> ContactsResult:
    """Правка имени, телефона, почты и компании лида (LH-1). Тот же нормализатор телефона, что у
    формы сайта; почта — нижний регистр и формат. Другой лид или клиент с тем же номером или почтой
    — `duplicates` в ответе, правка сохранена."""
    found = await container.lead_service.update_contacts(
        who, lead_id, body.model_dump(exclude_unset=True)
    )
    return ContactsResult(
        duplicates=[
            ContactDuplicate(kind=d.kind, id=d.id, name=d.name, field=d.field) for d in found
        ]
    )


@router.post("/leads/{lead_id}/actions/note", response_model=ActionResult)
async def note(
    lead_id: int, body: NoteCreate, who: DialogNoter, container: ContainerDep
) -> ActionResult:
    note_id = await container.lead_service.add_note(who, lead_id, body.text, body.visible_to_bot)
    return ActionResult(id=note_id)


@router.get("/leads/{lead_id}/decisions", response_model=DecisionsResponse)
async def lead_decisions(
    lead_id: int,
    _: Reader,
    container: ContainerDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> DecisionsResponse:
    async with container.session_factory() as session:
        lead = await _existing_lead(session, lead_id)
        runs = await repo.qualifier_runs(session, lead_id, limit)
        moves = await repo.transitions(session, lead_id, limit)
    items: list[QualifierRunItem | TransitionItem] = [
        QualifierRunItem(
            kind="qualifier",
            id=r.id,
            at=r.created_at,
            proposed_stage=r.proposed_stage,
            applied_stage=r.applied_stage,
            rejected_reason=r.rejected_reason,
            score_before=r.score_before,
            score_after=r.score_after,
            triggers_fired=list(r.triggers_fired or []),
            escalated=r.escalated,
            error=r.error,
            model=r.model,
            cost_usd=r.cost_usd,
            trace_id=r.trace_id,
            **qualifier_summary(r.output),
        )
        for r in runs
    ]
    items += [
        TransitionItem(
            kind="transition",
            id=t.id,
            at=t.created_at,
            from_stage=t.from_stage,
            to_stage=t.to_stage,
            source=t.source,
            actor_user_id=t.actor_user_id,
            reason=t.reason,
        )
        for t in moves
    ]
    items.sort(key=lambda i: i.at, reverse=True)
    return DecisionsResponse(
        lead_id=lead.id,
        stage=lead.stage,
        score=lead.score,
        owner_mode=lead.owner_mode,
        items=items[:limit],
    )
