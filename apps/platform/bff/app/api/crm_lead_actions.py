"""Ручки лида (LH-1, контракт: теги `messages` и `leads`): закрыть, передать коллеге, отбросить как
спам, тест или дубль, открыть заново, «Принято к сведению», отложить, правка контактов.

BFF проксирует к CRM с токеном сотрудника и проверяет раздел `crm.leads: full`. Права действия
(владелец лида, стадия, открытая передача) решает CRM: её отказы переводятся в `Error` с кодом CRM
в `details.reason`, ошибка поля формы — в `details.fields`. «Открыть заново» выбирает действие CRM
по стадии лида: из «Отказа» — «Забрать» (возвращает и отброшенного), у клиента — «Новая сделка».
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.api.crm_messages import API, LeadParam, Worker, _Crm, _lead_id
from app.clients import crm_models as crm
from app.clients.crm_proxy import CrmProxy
from app.clients.erp_company import ErpCompany
from app.crm_messages_view import person
from app.deps import Authed, require, require_any
from app.errors import PlatformError
from app.feeds.numbers import lead_id_of, lead_number
from app.rbac import allows
from app.schemas_crm_lead_actions import (
    AssignLeadIn,
    CloseLeadIn,
    CloseOptions,
    CloseReasonOption,
    DiscardLeadIn,
    HandedLeadRow,
    HandedLeadRows,
    HandLeadToPartnerIn,
    LeadContactsIn,
    LeadContactsSaved,
    LeadDuplicate,
    SnoozeLeadIn,
    SnoozePeriod,
)
from app.schemas_crm_leads import LeadBotLink, LostReasonNames, PhoneRequestResult
from app.schemas_crm_messages import LeadManagerList
from app.schemas_erp_catalog import rows_of
from app.schemas_integrations import ActionOk

router = APIRouter(tags=["messages"])

# RESP-1: «Чужие лиды» работает с лидами так же; что можно в самом лиде, решает CRM
Editor = Annotated[
    Authed, Depends(require_any(("crm.leads", "full"), ("crm.leads.override", "full")))
]
LeadsReader = Annotated[Authed, Depends(require("crm.leads", "read"))]
_SNOOZE: dict[SnoozePeriod, timedelta] = {
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "three_days": timedelta(days=3),
}
OK = ActionOk(id=None, ok=True)


@router.get(
    "/crm/lead-close-options", response_model=CloseOptions, operation_id="getCrmCloseOptions"
)
async def close_options(authed: Worker) -> CloseOptions:
    raw = await _Crm(authed).json("GET", f"{API}/leads/close_options")
    options = crm.CloseOptions.model_validate(raw)
    return CloseOptions(
        reasons=[
            CloseReasonOption(
                code=r.code,
                name=LostReasonNames(ru=r.name.ru, uz=r.name.uz, en=r.name.en),
                requires_comment=r.requires_comment,
            )
            for r in options.reasons or []
        ],
        lost_reasons=[r.name.ru for r in options.reasons or []],
        won_by_erp=options.won_by_erp,
    )


@router.get(
    "/crm/lead-colleagues", response_model=LeadManagerList, operation_id="listCrmLeadColleagues"
)
async def lead_colleagues(
    authed: Worker,
    lead: Annotated[
        str | None,
        Query(
            pattern=r"^[Ll]-?\d{1,9}$",
            description="Лид, которого передают: держателю зоны, передающему лида человека "
            "своей зоны, CRM отдаёт людей его зон и его самого.",
        ),
    ] = None,
) -> LeadManagerList:
    """Кому передать взятого лида: активные менеджеры, кроме самого сотрудника; держателю зоны
    при передаче лида его команды — люди его зон и он сам (список строит CRM)."""
    params = {"for_lead": _lead_id(lead)} if lead is not None else None
    rows = await CrmProxy(authed.call).get_list(crm.TeamMember, f"{API}/team", params=params)
    me = int(authed.data.user_id)
    items = [
        person(row.id, {row.id: row.full_name})
        for row in rows
        if params is not None or row.id != me
    ]
    return LeadManagerList(items=[item for item in items if item is not None])


@router.post(
    "/crm/messages/{lead}/request-phone",
    response_model=PhoneRequestResult,
    operation_id="requestCrmLeadPhone",
)
async def request_phone(lead: LeadParam, authed: Editor) -> PhoneRequestResult:
    """«Запросить номер» (КАН-4): канал выбирает CRM по выбору клиента, её отказ — как есть."""
    out = await _Crm(authed).json("POST", f"{API}/leads/{_lead_id(lead)}/actions/request_phone")
    result = crm.PhoneRequestOut.model_validate(out)
    return PhoneRequestResult(
        sent=result.sent,
        channel=result.channel.value if result.channel is not None else None,
        reason=result.reason.value if result.reason is not None else None,
    )


@router.post(
    "/crm/messages/{lead}/bot-link", response_model=LeadBotLink, operation_id="issueCrmLeadBotLink"
)
async def bot_link(lead: LeadParam, authed: Editor) -> LeadBotLink:
    """«Скопировать ссылку на бота» (КАН-5): подписанную ссылку на этого лида выдаёт CRM."""
    out = await _Crm(authed).json("POST", f"{API}/leads/{_lead_id(lead)}/bot_link")
    return LeadBotLink(url=crm.BotLinkOut.model_validate(out).url)


@router.post("/crm/messages/{lead}/close", response_model=ActionOk, operation_id="closeCrmLead")
async def close(lead: LeadParam, body: CloseLeadIn, authed: Editor) -> ActionOk:
    await _Crm(authed).json(
        "POST",
        f"{API}/leads/{_lead_id(lead)}/actions/close_{body.outcome}",
        body={"reason": body.reason, "lost_reason": body.lost_reason},
    )
    return OK


async def _partner_of(authed: Authed, partner: str) -> str:
    """Название партнёра из ERP: компания входит в тот же набор, что «Контрагенты → Партнёры» и поле
    выбора (`role=partner&only_role`), иначе 422 по `partner`. Тестовые не скрываются."""
    refused = PlatformError(
        "VALIDATION_FAILED",
        "Выберите партнёра из списка.",
        status_code=422,
        details={"fields": ["partner"], "reason": "partner_invalid"},
    )
    data = await ErpCompany(authed.call).data(
        "GET",
        "parties/organizations/",
        params={"role": "partner", "only_role": "true", "id": partner, "test": "all", "limit": 1},
    )
    row = next((r for r in rows_of(data) if str(r.get("id")) == partner), None)
    name = row.get("name") if row else None
    if not isinstance(name, str) or not name.strip():
        raise refused
    return name.strip()


@router.post(
    "/crm/messages/{lead}/hand-to-partner",
    response_model=ActionOk,
    operation_id="handCrmLeadToPartner",
)
async def hand_to_partner(lead: LeadParam, body: HandLeadToPartnerIn, authed: Editor) -> ActionOk:
    """«Закрыть» → «Передан партнёру»: партнёр обязателен и должен быть контрагентом ERP с ролью
    партнёра; в CRM уходит только его id, название и комментарий. Клиенту и партнёру ничего не
    отправляется (CRM письма не пишет)."""
    name = await _partner_of(authed, body.partner)
    await _Crm(authed).json(
        "POST",
        f"{API}/leads/{_lead_id(lead)}/actions/hand_to_partner",
        body={
            "partner_company_id": int(body.partner),
            "partner_name": name,
            "comment": (body.comment or "").strip() or None,
        },
    )
    return OK


@router.get(
    "/people/counterparties/{id}/handed-leads",
    response_model=HandedLeadRows,
    operation_id="listCounterpartyHandedLeads",
    tags=["chats"],
)
async def handed_leads(
    id: Annotated[str, Path(pattern=r"^[0-9]{1,18}$")], authed: LeadsReader
) -> HandedLeadRows:
    """История компании-партнёра: лиды, которые ей передали (CRM `GET /partners/{id}/leads`)."""
    raw = await _Crm(authed).json("GET", f"{API}/partners/{id}/leads")
    rows = crm.HandedLeadList.model_validate(raw).items
    return HandedLeadRows(
        items=[
            HandedLeadRow(
                lead=lead_number(row.lead_id),
                name=row.name,
                handed_at=row.handed_at,
                comment=row.comment,
            )
            for row in rows
        ]
    )


@router.post("/crm/messages/{lead}/assign", response_model=ActionOk, operation_id="assignCrmLead")
async def assign(lead: LeadParam, body: AssignLeadIn, authed: Editor) -> ActionOk:
    await _Crm(authed).json(
        "POST", f"{API}/leads/{_lead_id(lead)}/actions/assign", body={"user_id": int(body.user_id)}
    )
    return OK


@router.post("/crm/messages/{lead}/discard", response_model=ActionOk, operation_id="discardCrmLead")
async def discard(lead: LeadParam, body: DiscardLeadIn, authed: Editor) -> ActionOk:
    target = lead_id_of(body.duplicate_of) if body.duplicate_of else None
    await _Crm(authed).json(
        "POST",
        f"{API}/leads/{_lead_id(lead)}/actions/discard",
        body={"kind": body.kind, "duplicate_of": target},
    )
    return OK


@router.post("/crm/messages/{lead}/reopen", response_model=ActionOk, operation_id="reopenCrmLead")
async def reopen(lead: LeadParam, authed: Editor) -> ActionOk:
    api = _Crm(authed)
    lead_id = _lead_id(lead)
    raw = await api.json("GET", f"{API}/leads/{lead_id}")
    stage = raw.get("stage") if isinstance(raw, dict) else None
    action = {"lost": "take", "customer": "new_deal"}.get(str(stage))
    if action is None:
        raise PlatformError(
            "CONFLICT",
            "Лид не закрыт.",
            status_code=409,
            details={"reason": "not_closed"},
        )
    await api.json("POST", f"{API}/leads/{lead_id}/actions/{action}")
    return OK


@router.post(
    "/crm/messages/{lead}/acknowledge", response_model=ActionOk, operation_id="acknowledgeCrmLead"
)
async def acknowledge(lead: LeadParam, authed: Editor) -> ActionOk:
    await _Crm(authed).json("POST", f"{API}/leads/{_lead_id(lead)}/actions/acknowledge")
    return OK


@router.post("/crm/messages/{lead}/snooze", response_model=ActionOk, operation_id="snoozeCrmLead")
async def snooze(lead: LeadParam, body: SnoozeLeadIn, authed: Editor) -> ActionOk:
    until = datetime.now(UTC) + _SNOOZE[body.period]
    await _Crm(authed).json(
        "POST", f"{API}/leads/{_lead_id(lead)}/actions/snooze", body={"until": until.isoformat()}
    )
    return OK


@router.post(
    "/crm/messages/{lead}/unsnooze", response_model=ActionOk, operation_id="unsnoozeCrmLead"
)
async def unsnooze(lead: LeadParam, authed: Editor) -> ActionOk:
    await _Crm(authed).json("POST", f"{API}/leads/{_lead_id(lead)}/actions/unsnooze")
    return OK


@router.patch(
    "/crm/leads/{lead}",
    response_model=LeadContactsSaved,
    tags=["leads"],
    operation_id="updateCrmLead",
)
async def update_lead(lead: LeadParam, body: LeadContactsIn, authed: Editor) -> LeadContactsSaved:
    """Правка имени, телефона, почты и компании (CRM `PATCH /leads/{id}`); дубль — в ответе."""
    raw = await _Crm(authed).json(
        "PATCH", f"{API}/leads/{_lead_id(lead)}", body=body.model_dump(exclude_unset=True)
    )
    result = crm.ContactsResult.model_validate(raw)
    sees_clients = allows(authed.access, "crm.clients", "read")
    return LeadContactsSaved(
        duplicates=[
            LeadDuplicate(
                kind=d.kind.value,
                lead=lead_number(d.id) if d.kind.value == "lead" else None,
                # название и карточка клиента — тем, кто читает клиентов; остальные видят только вид
                client_id=d.id if d.kind.value == "client" and sees_clients else None,
                name=d.name if d.kind.value == "lead" or sees_clients else "",
                field=d.field.value,
            )
            for d in result.duplicates or []
        ]
    )
