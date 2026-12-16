"""Клиенты · Клиенты (W16-D1-2b, контракт: tag `clients`): список, карточка 360°,
приглашение в кабинет.

BFF проксирует к CRM с токеном сотрудника; раздел каталога — `crm.clients`: список и карточка — от
чтения, «Отправить приглашение повторно» — полный; 403 — до CRM. Карточка собирается из четырёх
ответов CRM: клиент обязателен (нет — 404), контакты, заявки и документы — нет, раздел пустой и
помечен в `sources` как `unavailable`.
"""

import asyncio
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import TypeAdapter, ValidationError

from app.api.people_pictures import logo_urls
from app.clients import crm_models as crm
from app.clients.crm_proxy import CrmProxy
from app.crm_clients_view import (
    CrmClientDetail,
    CrmClientItem,
    CrmContacts,
    CrmDeal,
    CrmDocument,
    client_card,
    client_row,
    recent_first,
)
from app.crm_leads_view import invitation_of
from app.deps import Authed, require
from app.eds_projects import ErpProjects
from app.errors import PlatformError
from app.feeds.numbers import lead_id_of
from app.row_roles import company_cabinet, company_role_states
from app.schemas_crm_leads import (
    ClientCard,
    ClientContactCreated,
    ClientContactIn,
    ClientInvitation,
    ClientList,
    InvitationResendIn,
    PartnerRequestDecision,
)

router = APIRouter(tags=["clients"])

API = "/api/v1"
Reader = Annotated[Authed, Depends(require("crm.clients", "read"))]
Writer = Annotated[Authed, Depends(require("crm.clients", "full"))]
ClientId = Annotated[int, Path(ge=1)]


@router.get("/crm/clients", response_model=ClientList, operation_id="listCrmClients")
async def list_clients(
    authed: Reader,
    q: Annotated[str | None, Query(max_length=100)] = None,
    test: Annotated[
        Literal["only", "all"] | None,
        Query(description="ТЕСТ-1: без параметра тестовых нет; only — вкладка «Тестовые»"),
    ] = None,
) -> ClientList:
    params: dict[str, str] = {}
    if q and q.strip():
        params["q"] = q.strip()
    if test:
        params["test"] = test
    rows = await CrmProxy(authed.call).get_list(
        CrmClientItem, f"{API}/clients", params=params or None
    )
    logos = await logo_urls(authed, [r.erp_company_id for r in rows if r.erp_company_id])
    roles = await company_role_states(authed, [r.erp_company_id for r in rows if r.erp_company_id])
    items = [
        client_row(r).model_copy(
            update={
                "logo_url": logos.get(r.erp_company_id or 0),
                "company_id": str(r.erp_company_id) if r.erp_company_id else None,
                "roles": roles.get(r.erp_company_id or 0),
            }
        )
        for r in rows
    ]
    return ClientList(items=recent_first(items))


async def _part[T](proxy: CrmProxy, adapter: TypeAdapter[T], path: str, **params: Any) -> T | None:
    """Часть карточки: CRM не ответила или ответила не той формой — `None` (раздел без данных)."""
    try:
        body = await proxy.request("GET", path, params=params or None)
        return adapter.validate_python(body)
    except (PlatformError, ValidationError):
        return None


@router.get("/crm/clients/{id}", response_model=ClientCard, operation_id="getCrmClient")
async def get_client(id: ClientId, authed: Reader) -> ClientCard:
    proxy = CrmProxy(authed.call)
    detail, contacts, deals, documents = await asyncio.gather(
        proxy.get_model(CrmClientDetail, "GET", f"{API}/clients/{id}"),
        _part(proxy, TypeAdapter(CrmContacts), f"{API}/clients/{id}/contacts"),
        _part(proxy, TypeAdapter(list[CrmDeal]), f"{API}/deals", client_id=id),
        _part(proxy, TypeAdapter(list[CrmDocument]), f"{API}/documents", client_id=id),
    )
    card = client_card(detail, contacts, deals, documents)
    cabinet = await company_cabinet(authed, detail.erp_company_id)
    card.in_cabinet, card.cabinet_last_login_at = cabinet
    await _erp_words_for_projects(authed, card)
    return card


async def _erp_words_for_projects(authed: Authed, card: ClientCard) -> None:
    """У проекта слово «что видит клиент» берём у ERP, а не из зеркала CRM.

    Зеркало знает только стадию: после «Принять редакцию» в Кабинете оно всё ещё говорило
    «Согласуйте редакцию договора». Нет прав или ERP не ответила — остаётся слово зеркала.
    """
    rows = [r for r in card.requests if r.project and r.number]
    if not rows:
        return
    projects = ErpProjects(authed.call)
    words = await asyncio.gather(*(projects.client_status_by_number(r.number or "") for r in rows))
    for row, word in zip(rows, words, strict=True):
        if word is not None:
            row.client_sees = word


RequestId = Annotated[int, Path(ge=1)]


@router.post(
    "/crm/clients/{id}/partner-requests/{request_id}/confirm",
    response_model=PartnerRequestDecision,
    operation_id="confirmCrmPartnerRequest",
)
async def confirm_partner_request(
    id: ClientId, request_id: RequestId, authed: Writer
) -> PartnerRequestDecision:
    """«Это та же компания» (PART-CRM): найденный клиент сопоставляется компании ERP партнёра."""
    await CrmProxy(authed.call).get_model(
        crm.ActionResult, "POST", f"{API}/clients/{id}/partner-requests/{request_id}/confirm"
    )
    return PartnerRequestDecision(client_id=id)


@router.post(
    "/crm/clients/{id}/partner-requests/{request_id}/decline",
    response_model=PartnerRequestDecision,
    operation_id="declineCrmPartnerRequest",
)
async def decline_partner_request(
    id: ClientId, request_id: RequestId, authed: Writer
) -> PartnerRequestDecision:
    """«Нет — завести нового клиента» (PART-CRM): для партнёра создаётся новый клиент CRM."""
    created = await CrmProxy(authed.call).get_model(
        crm.Created,
        "POST",
        f"{API}/clients/{id}/partner-requests/{request_id}/decline",
        expected=201,
    )
    return PartnerRequestDecision(client_id=created.id)


@router.post(
    "/crm/clients/{id}/contacts",
    response_model=ClientContactCreated,
    status_code=201,
    operation_id="addCrmClientContact",
)
async def add_client_contact(
    id: ClientId, body: ClientContactIn, authed: Writer
) -> ClientContactCreated:
    """«Добавить человека» (CP-ADD-PERSON): контакты клиента ведёт CRM. Совпадение по телефону
    или почте с контактом компании CRM отдаёт 409 `contact_matches_existing` (тот же сопоставитель,
    что у заявки); «Другой человек» — `new_person`."""
    created = await CrmProxy(authed.call).get_model(
        crm.Created,
        "POST",
        f"{API}/clients/{id}/contacts",
        json=body.model_dump(),
        expected=201,
    )
    return ClientContactCreated(id=created.id)


@router.post(
    "/crm/clients/{id}/contacts/from-lead/{lead}",
    response_model=ClientContactCreated,
    status_code=201,
    operation_id="addCrmClientContactFromLead",
)
async def add_client_contact_from_lead(
    id: ClientId, lead: Annotated[str, Path(pattern=r"^L-\d{4,}$")], authed: Writer
) -> ClientContactCreated:
    """«Добавить в контакты» из переписки: имя и каналы CRM берёт из лида."""
    lead_id = lead_id_of(lead)
    if lead_id is None:
        raise PlatformError("NOT_FOUND", "Лид не найден.", status_code=404)
    created = await CrmProxy(authed.call).get_model(
        crm.Created,
        "POST",
        f"{API}/clients/{id}/contacts/from-lead/{lead_id}",
        expected=201,
    )
    return ClientContactCreated(id=created.id)


@router.post(
    "/crm/clients/{id}/invitation",
    response_model=ClientInvitation,
    operation_id="resendCrmClientInvitation",
)
async def resend_invitation(
    id: ClientId,
    body: InvitationResendIn,
    authed: Writer,
) -> ClientInvitation:
    out = await CrmProxy(authed.call).get_model(
        crm.InvitationOut, "POST", f"{API}/clients/{id}/invitation", json=body.model_dump()
    )
    return invitation_of(out)


@router.post(
    "/crm/clients/{id}/invitation/revoke",
    response_model=ClientInvitation,
    operation_id="revokeCrmClientInvitation",
)
async def revoke_invitation(id: ClientId, authed: Writer) -> ClientInvitation:
    """«Отозвать приглашение»: гасит ссылку и код письма в ERP; использованное — 409."""
    out = await CrmProxy(authed.call).get_model(
        crm.InvitationOut, "POST", f"{API}/clients/{id}/invitation/revoke"
    )
    return invitation_of(out)
