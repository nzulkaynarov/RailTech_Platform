"""Клиенты, документы, привязка Telegram, сервисные запросы (PLAN Фаза 6, SPEC §10.1)."""

from collections.abc import Sequence
from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ContainerDep, require
from app.container import Container
from app.domain.errors import NotFoundError
from app.models.clients import Client, Document, DocumentAccessLog, ServiceRequest
from app.models.leads import Lead, TelegramIdentity
from app.repositories import clients as clients_repo
from app.repositories import service_requests
from app.repositories.service_requests import RequestStatus
from app.schemas.clients import (
    AccessOut,
    ClientCreate,
    ClientDetail,
    ClientListItem,
    ClientOut,
    ClientReceivablesOut,
    ClientUpdate,
    ConsentRecord,
    ConsentResult,
    DocType,
    DocumentOut,
    DocumentUpdate,
    DoNotWorkOut,
    IdentityOut,
    LeadBrief,
    LinkTelegram,
    MakeCustomer,
    MoneyOut,
    PartnerRequestContact,
    PartnerRequestOut,
    ServiceRequestClose,
    ServiceRequestItem,
    ServiceRequestOut,
)
from app.schemas.kb_admin import Created
from app.schemas.leads import ActionResult
from app.schemas.notices import InvitationOut, InviteRequest
from app.security import audit
from app.security.principal import Principal
from app.services.client_contacts import lead_contact_values
from app.services.documents import MAX_BYTES, NewDocument
from app.services.request_contacts import lead_identity, lead_person_contact

router = APIRouter(prefix="/api/v1", tags=["clients"])

ClientReader = Annotated[Principal, Depends(require("clients", "read"))]
ClientWriter = Annotated[Principal, Depends(require("clients", "write"))]
DocReader = Annotated[Principal, Depends(require("documents", "read"))]
DocWriter = Annotated[Principal, Depends(require("documents", "write"))]


def _client_out(c: Client, today: date) -> ClientOut:
    out = ClientOut.model_validate(c, from_attributes=True)
    mark = c.do_not_work_on(today)
    out.do_not_work = DoNotWorkOut(**mark) if mark is not None else None
    return out


async def _today(container: Container) -> date:
    """«Сегодня» по часовому поясу из настроек (`business_hours.timezone`), как расходы и бюджет."""
    tz = (await container.settings_service.get()).business_hours.timezone
    return datetime.now(ZoneInfo(tz)).date()


@router.get("/clients", response_model=list[ClientListItem])
async def list_clients(
    _: ClientReader,
    container: ContainerDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    test: Annotated[
        Literal["only", "all"] | None,
        Query(
            description="ТЕСТ-1: без параметра тестовых компаний нет; only — только они; all — все"
        ),
    ] = None,
) -> list[ClientListItem]:
    async with container.session_factory() as session:
        rows = await clients_repo.list_with_stats(session, q, 500, test)
    today = await _today(container)
    return [
        ClientListItem(
            **_client_out(c, today).model_dump(), open_deals=deals, last_activity_at=last
        )
        for c, deals, last in rows
    ]


@router.post("/clients", response_model=Created, status_code=status.HTTP_201_CREATED)
async def create_client(body: ClientCreate, who: ClientWriter, container: ContainerDep) -> Created:
    return Created(id=await container.client_service.create(who, body.name, body.inn, body.segment))


async def _lead_briefs(
    session: AsyncSession, client: Client, leads: Sequence[Lead]
) -> list[LeadBrief]:
    """Лиды клиента; у каждого — контакт, который и есть этот человек, или «можно добавить»."""
    out = []
    for lead in leads:
        brief = LeadBrief.model_validate(lead, from_attributes=True)
        known = await lead_person_contact(session, client, lead)
        brief.contact_id = known.id if known else None
        if known is None:
            identity = await lead_identity(session, lead)
            brief.can_add_contact = lead_contact_values(client.id, lead, identity) is not None
        out.append(brief)
    return out


@router.get("/clients/{client_id}", response_model=ClientDetail)
async def get_client(client_id: int, _: ClientReader, container: ContainerDep) -> ClientDetail:
    async with container.session_factory() as session:
        client = await session.get(Client, client_id)
        if client is None:
            raise NotFoundError("client not found")
        leads = (await session.scalars(select(Lead).where(Lead.client_id == client_id))).all()
        linked = await _identities(session, TelegramIdentity.client_id == client_id)
        candidates = await _identities(
            session,
            TelegramIdentity.lead_id.in_([lead.id for lead in leads]),
            TelegramIdentity.client_id.is_(None),
        )
        requests = (
            await session.scalars(
                select(ServiceRequest)
                .where(ServiceRequest.client_id == client_id)
                .order_by(ServiceRequest.id.desc())
            )
        ).all()
        invitation = await container.portal_invites.current(session, client_id)
        partner_requests = await container.partner_clients.pending_of(session, client_id)
        leads_out = await _lead_briefs(session, client, leads)
    return ClientDetail(
        **_client_out(client, await _today(container)).model_dump(),
        partner_requests=[
            PartnerRequestOut(
                id=r.id,
                erp_company_id=r.erp_company_id,
                company_name=r.company_name,
                matched_by=r.matched_by,
                contacts=[PartnerRequestContact(full_name=n, email=e) for n, e in r.contacts],
                created_at=r.created_at,
                request=r.request,
            )
            for r in partner_requests
        ],
        invitation=invitation,
        identities=linked,
        candidates=candidates,
        leads=leads_out,
        service_requests=[
            ServiceRequestOut.model_validate(r, from_attributes=True) for r in requests
        ],
    )


@router.post(
    "/clients/{client_id}/partner-requests/{request_id}/confirm", response_model=ActionResult
)
async def confirm_partner_request(
    client_id: int, request_id: int, who: ClientWriter, container: ContainerDep
) -> ActionResult:
    """«Это та же компания» (PART-CRM): клиент сопоставляется компании ERP партнёра, контакты
    запроса добавляются, ERP получает `partner.client_resolved` со статусом `linked`.

    404 — заявки нет или она уже решена; 409 — клиент или компания ERP уже сопоставлены.
    """
    await container.partner_clients.confirm(who, client_id, request_id)
    return ActionResult()


@router.post(
    "/clients/{client_id}/partner-requests/{request_id}/decline",
    response_model=Created,
    status_code=status.HTTP_201_CREATED,
)
async def decline_partner_request(
    client_id: int, request_id: int, who: ClientWriter, container: ContainerDep
) -> Created:
    """«Нет — завести нового клиента» (PART-CRM): найденный клиент не меняется, для партнёра
    создаётся новый клиент, ERP получает `linked`. Ответ — id нового клиента."""
    return Created(id=await container.partner_clients.decline(who, client_id, request_id))


@router.post("/clients/{client_id}/invitation", response_model=InvitationOut)
async def resend_invitation(
    client_id: int, body: InviteRequest, who: ClientWriter, container: ContainerDep
) -> InvitationOut:
    """«Отправить приглашение в кабинет» выбранным каналом (D1-9): e-mail, Telegram или оба.

    Ответ 200 всегда описывает итог попытки: `status=failed` с `error` и `error_text` — приглашение
    не ушло (у контакта нет почты, он не писал боту, почта не отработала). 409
    `invite_in_progress` — приглашение этому клиенту сейчас выпускается; 409 `client_not_in_erp` —
    клиент ещё не передан в ERP; 404 — клиента или контакта нет. `suggested_channel` в ответе — чем
    повторить, если не получилось.
    """
    return await container.portal_invites.resend(who, client_id, body.channel, body.contact_id)


@router.post("/clients/{client_id}/invitation/revoke", response_model=InvitationOut)
async def revoke_invitation(
    client_id: int, who: ClientWriter, container: ContainerDep
) -> InvitationOut:
    """«Отозвать приглашение»: неиспользованная ссылка и код письма-приглашения гасятся в ERP,
    попытка получает `revoked_at`. 409 `invite_used` — человек уже вошёл (для этого приостановка
    доступа), `invite_not_active` — отзывать нечего, `client_not_in_erp`; 404 — клиента нет."""
    return await container.portal_invites.revoke(who, client_id)


@router.get("/clients/{client_id}/erp-receivables", response_model=ClientReceivablesOut)
async def get_client_receivables(
    client_id: int, _: ClientReader, container: ContainerDep
) -> ClientReceivablesOut:
    """Долг клиента по валютам из ERP (`CompanySummary.receivables_by_currency`), шов 0.3.0.

    Сбой ERP — не ошибка: `status="unavailable"` (блок в карточке скрыт), ответ всегда 200.
    404 — только если клиента нет в CRM.
    """
    result = await container.erp_client_card.receivables(client_id)
    return ClientReceivablesOut(
        status=result.status,
        receivables=[MoneyOut(amount=m.amount, currency=m.currency) for m in result.receivables],
        reason=result.reason,
        retry_after_s=result.retry_after_s,
    )


async def _identities(session: AsyncSession, *conditions: object) -> list[IdentityOut]:
    rows = (await session.scalars(select(TelegramIdentity).where(*conditions))).all()  # type: ignore[arg-type]
    return [IdentityOut.model_validate(i, from_attributes=True) for i in rows]


@router.patch("/clients/{client_id}", response_model=ActionResult)
async def update_client(
    client_id: int, body: ClientUpdate, who: ClientWriter, container: ContainerDep
) -> ActionResult:
    await container.client_service.update(who, client_id, body.model_dump(exclude_unset=True))
    return ActionResult()


@router.post("/clients/{client_id}/telegram", response_model=ActionResult)
async def link_telegram(
    client_id: int, body: LinkTelegram, who: ClientWriter, container: ContainerDep
) -> ActionResult:
    await container.client_service.link_identity(who, client_id, body.tg_user_id)
    return ActionResult()


@router.delete("/clients/{client_id}/telegram/{tg_user_id}", response_model=ActionResult)
async def unlink_telegram(
    client_id: int, tg_user_id: int, who: ClientWriter, container: ContainerDep
) -> ActionResult:
    await container.client_service.unlink_identity(who, client_id, tg_user_id)
    return ActionResult()


@router.post(
    "/leads/{lead_id}/actions/make_customer",
    response_model=Created,
    status_code=status.HTTP_201_CREATED,
)
async def make_customer(
    lead_id: int, body: MakeCustomer, who: ClientWriter, container: ContainerDep
) -> Created:
    """«Сделать клиентом» / «Передать в бэк-офис» (ADR-0022).

    Ошибки (ADR-0017, `details.reason`): `deal_not_closed` (409), `not_lead_owner` (403),
    `handoff_no_consent` (422 — в режиме `erp` лид не давал согласие, ERP его не выдумывает),
    `telegram_linked_elsewhere` (409), `erp_not_configured` (409).

    В режиме `erp` клиент и стадия лида коммитятся сразу, передача в ERP идёт задачей после коммита
    (FIX-31): её состояние — `erp_handoff_status` / `erp_handoff_error` клиента
    (`GET /clients/{id}`);
    повторить после ошибки — тот же вызов с тем же `client_id`.
    """
    client_id = await container.client_service.make_customer(
        who, lead_id, body.client_id, body.new_client_name
    )
    return Created(id=client_id)


@router.post("/leads/{lead_id}/actions/record_consent", response_model=ConsentResult)
async def record_consent(
    lead_id: int, body: ConsentRecord, who: ClientWriter, container: ContainerDep
) -> ConsentResult:
    """«Согласие получено» (FIX-57, D-8): сотрудник отмечает согласие лида, заведённого вручную
    (звонок, письмо, бумага) — без него «Передать в бэк-офис» даёт 422 `handoff_no_consent`.

    Право — как у «Передать в бэк-офис» (`clients:write`; чужого лида — только админ, 403
    `not_lead_owner`). В аудите `lead.consent_recorded`: кто, когда, способ, комментарий.
    Повторная отметка идемпотентна (`recorded: false`), согласие лида из бота или формы не
    перезаписывается.
    """
    recorded = await container.lead_consent_service.record(who, lead_id, body.method, body.comment)
    return ConsentResult(recorded=recorded)


@router.get("/service-requests", response_model=list[ServiceRequestItem])
async def list_service_requests(
    _: ClientReader,
    container: ContainerDep,
    status_: Annotated[RequestStatus, Query(alias="status")] = "open",
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[ServiceRequestItem]:
    """Запросы клиентов (Q-017): открытые — во «Входящих», кто ждёт дольше, первыми."""
    async with container.session_factory() as session:
        rows = await service_requests.list_with_clients(session, status_, limit)
    return [
        ServiceRequestItem(
            id=r.id,
            client_id=r.client_id,
            client_name=name,
            lead_id=r.lead_id,
            summary=r.summary,
            status=r.status,
            resolution=r.resolution,
            closed_at=r.closed_at,
            created_at=r.created_at,
        )
        for r, name in rows
    ]


@router.post("/service-requests/{request_id}/close", response_model=ActionResult)
async def close_service_request(
    request_id: int, body: ServiceRequestClose, who: ClientWriter, container: ContainerDep
) -> ActionResult:
    await container.client_service.close_service_request(who, request_id, body.resolution)
    return ActionResult()


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(
    _: DocReader,
    container: ContainerDep,
    client_id: int | None = None,
    type: DocType | None = None,
) -> list[DocumentOut]:
    stmt = select(Document).order_by(Document.doc_date.desc().nulls_last(), Document.id.desc())
    if client_id is not None:
        stmt = stmt.where(Document.client_id == client_id)
    if type is not None:
        stmt = stmt.where(Document.type == type)
    async with container.session_factory() as session:
        rows = (await session.scalars(stmt.limit(500))).all()
    return [DocumentOut.model_validate(d, from_attributes=True) for d in rows]


@router.post("/documents", response_model=Created, status_code=status.HTTP_201_CREATED)
async def upload_document(
    who: DocWriter,
    container: ContainerDep,
    file: Annotated[UploadFile, File()],
    client_id: Annotated[int, Form()],
    type: Annotated[DocType, Form()],
    title: Annotated[str, Form(min_length=1, max_length=500)],
    number: Annotated[str | None, Form(max_length=64)] = None,
    doc_date: Annotated[date | None, Form()] = None,
    visible: Annotated[bool, Form()] = True,
) -> Created:
    content = await file.read(MAX_BYTES + 1)
    new = NewDocument(
        client_id=client_id,
        type=type,
        title=title,
        filename=file.filename or "document",
        content=content,
        number=number,
        doc_date=doc_date,
        visible=visible,
        mime=file.content_type,
    )
    return Created(id=await container.document_service.upload(who, new))


@router.patch("/documents/{document_id}", response_model=ActionResult)
async def update_document(
    document_id: int, body: DocumentUpdate, who: DocWriter, container: ContainerDep
) -> ActionResult:
    async with container.session_factory() as session, session.begin():
        row = await session.get(Document, document_id, with_for_update=True)
        if row is None:
            raise NotFoundError("document not found")
        changes = body.model_dump(exclude_unset=True)
        before = {k: str(getattr(row, k)) for k in changes}
        for key, value in changes.items():
            setattr(row, key, value)
        await audit.record(
            session,
            who.actor,
            "document.update",
            "document",
            document_id,
            before=before,
            after={k: str(v) for k, v in changes.items()},
        )
    return ActionResult()


@router.get("/documents/{document_id}/download")
async def download_document(document_id: int, who: DocReader, container: ContainerDep) -> Response:
    content, filename, mime = await container.document_service.download(who, document_id)
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(content, media_type=mime, headers=headers)


@router.get("/documents/{document_id}/access", response_model=list[AccessOut])
async def document_access(
    document_id: int, _: DocReader, container: ContainerDep
) -> list[AccessOut]:
    async with container.session_factory() as session:
        rows = (
            await session.scalars(
                select(DocumentAccessLog)
                .where(DocumentAccessLog.document_id == document_id)
                .order_by(DocumentAccessLog.id.desc())
                .limit(200)
            )
        ).all()
    return [AccessOut.model_validate(r, from_attributes=True) for r in rows]
