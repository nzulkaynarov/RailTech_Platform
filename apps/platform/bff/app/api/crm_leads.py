"""Клиенты · Лиды (W16-D1-2b, контракт: tag `leads`): список и карточка лида.

BFF проксирует к CRM с токеном сотрудника; раздел каталога — `crm.leads` от чтения, 403 — до CRM.
Вкладка — статус Платформы CRM `platform_status` (CRM-02), «мои» — `owner=me`, «просроченные» —
`overdue=true`, канал — `source`; страница и итог — у CRM. Карточка — `GET /leads/{id}`, последние
сообщения, клиент лида; без сообщений или клиента карточка всё равно открывается.
"""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Path, Query, Request, status

from app.api.crm_messages import _Crm, _lead_id
from app.api.eds_documents import _read_limited
from app.api.people_contacts import ask_partner_hint
from app.clients import crm_models as crm
from app.clients.crm_proxy import CrmProxy, crm_error
from app.crm_leads_view import client_short, lead_card, lead_request, lead_row, list_params
from app.deps import Authed, require, require_any
from app.errors import PlatformError, backend_unavailable
from app.feeds.numbers import lead_number
from app.schemas_crm_leads import (
    LeadCard,
    LeadCreated,
    LeadFileAttached,
    LeadIn,
    LeadPage,
    LeadScope,
    LeadTab,
    LeadView,
    LeadViewCounts,
    PartnerHint,
)

router = APIRouter(tags=["leads"])

API = "/api/v1"
# Реестр лидов или первая линия (`crm.leads.triage`, D17G-1).
Reader = Annotated[
    Authed, Depends(require_any(("crm.leads", "read"), ("crm.leads.triage", "full")))
]
LeadParam = Annotated[str, Path(pattern=r"^[Ll]-?\d{1,9}$")]
Creator = Annotated[Authed, Depends(require("crm.leads", "full"))]


# Порядок (Х-15): `field` — по возрастанию, `-field` — по убыванию; без него — новые сверху.
LEAD_SORT = r"^-?(waiting|last_message|created)$"


@router.get("/crm/leads", response_model=LeadPage, operation_id="listCrmLeads")
async def list_leads(
    authed: Reader,
    tab: LeadTab = "all",
    scope: LeadScope = "all",
    view: LeadView | None = None,
    owner: Annotated[str | None, Query(pattern=r"^(me|none|\d+)$")] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    channel: Annotated[str | None, Query(pattern=r"^[a-z][a-z_]{0,15}$")] = None,
    sort: Annotated[str | None, Query(pattern=LEAD_SORT)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> LeadPage:
    api = _Crm(authed)
    params = list_params(tab, scope, q, channel, offset, limit, sort, view, owner)
    raw = await api.json("GET", f"{API}/leads", params=params)
    body = raw if isinstance(raw, dict) else {}
    leads = [crm.LeadOut.model_validate(item) for item in body.get("items") or []]
    total = body.get("total")
    now = datetime.now(UTC)
    late = await _late_ids(api, view, leads)
    return LeadPage(
        items=[lead_row(lead, {}, now, late) for lead in leads],
        total=total if isinstance(total, int) and total >= 0 else len(leads),
    )


async def _late_ids(api: _Crm, view: str | None, leads: list[crm.LeadOut]) -> frozenset[int] | None:
    """Строки списка в «Просроченных» (ЛИД-2: колонка «Ждёт» красная). `overdue` — все строки;
    без вида, «закрытые» и пустая страница — никто; остальным — один запрос `view=overdue`,
    сбой CRM — без пометки, список открывается."""
    if view == "overdue":
        return frozenset(lead.id for lead in leads)
    if view in (None, "closed") or not leads:
        return None
    raw = await _soft(api, f"{API}/leads", {"view": "overdue", "limit": 100})
    items = raw.get("items") if isinstance(raw, dict) else None
    ids = {item.get("id") for item in items or [] if isinstance(item, dict)}
    return frozenset(i for i in ids if isinstance(i, int))


@router.get(
    "/crm/leads/view-counts", response_model=LeadViewCounts, operation_id="getCrmLeadViewCounts"
)
async def lead_view_counts(authed: Reader) -> LeadViewCounts:
    """Числа видов списка (ЛИД-2): CRM `GET /leads/view-counts`, то же правило, что у списка."""
    raw = await _Crm(authed).json("GET", f"{API}/leads/view-counts")
    return LeadViewCounts.model_validate(raw if isinstance(raw, dict) else {})


async def _soft(api: _Crm, path: str, params: dict[str, Any] | None = None) -> Any:
    """Дополнение карточки: сбой CRM — без него, карточка открывается."""
    try:
        return await api.json("GET", path, params=params)
    except PlatformError:
        return None


async def _partner_hint(authed: Authed, detail: crm.LeadDetail) -> PartnerHint | None:
    """PARTNER-GUARD: лид (по почте и названию компании) уже на пути партнёра — решает ERP.

    Лид с клиентом, закрытый лид (в том числе переданный как партнёр) и лид без почты и названия
    вопроса не требуют. Сбой ERP — без подсказки: карточка лида открывается, а мастер заявки
    просто не предупреждает."""
    if detail.client_id or detail.discarded_kind or detail.handed_to_partner:
        return None
    try:
        return await ask_partner_hint(authed, email=detail.email, name=detail.company_name)
    except PlatformError:
        return None


@router.get("/crm/leads/{lead}", response_model=LeadCard, operation_id="getCrmLead")
async def get_lead(lead: LeadParam, authed: Reader) -> LeadCard:
    lead_id = _lead_id(lead)
    api = _Crm(authed)
    raw, names, messages_raw = await asyncio.gather(
        api.json("GET", f"{API}/leads/{lead_id}"),
        api.names(),
        _soft(api, f"{API}/leads/{lead_id}/messages", {"limit": 5}),
    )
    detail = crm.LeadDetail.model_validate(raw)
    client_raw, products, deals_raw = await asyncio.gather(
        _soft(api, f"{API}/clients/{detail.client_id}") if detail.client_id else _none(),
        api.products(list(detail.product_interest)),
        _soft(api, f"{API}/deals", {"client_id": detail.client_id})
        if detail.client_id
        else _none(),
    )
    messages = [crm.MessageOut.model_validate(m) for m in messages_raw or []]
    card = lead_card(detail, names, products, messages, client_short(client_raw, detail))
    card.request = lead_request(deals_raw, lead_id)
    card.partner_hint = await _partner_hint(authed, detail)
    return card


async def _none() -> None:
    return None


def _create_error(response: httpx.Response) -> PlatformError:
    """Отказ CRM на «новый лид»: поле — в `fields`, дубль — номер лида или id клиента."""
    error = crm_error(response)
    try:
        raw = response.json()["details"]
    except (ValueError, KeyError, TypeError):
        raw = None
    details = raw if isinstance(raw, dict) else {}
    extra: dict[str, Any] = {}
    field = details.get("field")
    if isinstance(field, str) and field in ("phone", "email", "name", "company", "need"):
        extra["fields"] = [field]
    if details.get("domain_missing") is True:  # the address is well-formed, its domain is not
        extra["domain_missing"] = True
    lead_id = details.get("lead_id")
    if isinstance(lead_id, int) and not isinstance(lead_id, bool):
        extra["lead"] = lead_number(lead_id)
    client_id = details.get("client_id")
    if isinstance(client_id, int) and not isinstance(client_id, bool):
        extra["client_id"] = client_id
    if extra:
        error.body.details = {**(error.body.details or {}), **extra}
    return error


@router.post(
    "/crm/leads",
    response_model=LeadCreated,
    status_code=status.HTTP_201_CREATED,
    operation_id="createCrmLead",
)
async def create_lead(body: LeadIn, authed: Creator) -> LeadCreated:
    """«Создать · Лид» (план 2026-11-12 п. 0.1): CRM `POST /leads`, создавший — ответственный."""
    response = await CrmProxy(authed.call).raw(
        "POST", f"{API}/leads", json=body.model_dump(exclude_none=True)
    )
    if response.status_code not in (200, 201):
        raise _create_error(response)
    try:
        created = response.json()["id"]
    except (ValueError, KeyError, TypeError) as exc:
        raise backend_unavailable("crm", "bad_response") from exc
    if not isinstance(created, int) or isinstance(created, bool):
        raise backend_unavailable("crm", "bad_response")
    return LeadCreated(lead=lead_number(created))


@router.post(
    "/crm/leads/{lead}/files",
    response_model=LeadFileAttached,
    status_code=status.HTTP_201_CREATED,
    operation_id="attachCrmLeadFile",
)
async def attach_lead_file(lead: LeadParam, request: Request, authed: Creator) -> LeadFileAttached:
    """Файл клиента к лиду, заведённому в «Создать · Лид» (ЛИД-ФАЙЛ-1): CRM кладёт его
    вложением сообщения клиента, дальше он идёт путём файлов лида — «В заявку», форма заявки,
    исходники расчёта. Тело — multipart, до 25 МБ."""
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise PlatformError(
            "VALIDATION_FAILED",
            "Приложите файл к запросу.",
            status_code=422,
            details={"fields": ["file"], "reason": "multipart_required"},
        )
    body = await _read_limited(request)
    out = await CrmProxy(authed.call).get_model(
        crm.Created,
        "POST",
        f"{API}/leads/{_lead_id(lead)}/files",
        expected=201,
        content=body,
        content_type=content_type,
    )
    return LeadFileAttached(lead=lead_number(_lead_id(lead)), message=out.id)
