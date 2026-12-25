"""EDS · КП на одобрение и документы на согласовании (контракт: tag `eds-approvals`, 0.24.0; D1-4).

BFF не решает: маршрут, шаги, чек-лист КП (визы и маржа блокируют, срок — предупреждение, C1-G-1)
и право решать шаг проверяет EDS. Здесь — доступ к разделам каталога (КП — `eds.drafts`: чтение
видит менеджер, решает директор; документы — `eds.memo.approve`, чтение также у автора —
`eds.memo.create`), вызовы EDS с токеном доступа EDS (обмен токена сотрудника CRM `aud=eds`), состав
КП и контакт клиента из ERP с частичным ответом `sources`, вырезание себестоимости и маржи у роли
без группы `cost_margin`, адресация и по id, и по номеру (`КП-2026/115`, `СЗ-2026/014`), перевод
ошибок решения в формат `Error`.
"""

from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.eds_documents import FileStream
from app.api.eds_projects import _scan_body
from app.deps import Authed, require, require_any
from app.eds_approvals import (
    decision_error,
    evidence_path,
    hand_over_quote,
    memo_card,
    memo_document_id,
    memo_page,
    not_found,
    pdf_conflict,
    quote_card,
    quote_page,
    quote_pdf_path,
    quote_route_id,
    record_client_decision,
    revoke_client_link,
    send_quote,
    signing_document,
    signing_file_path,
    signing_page,
    stage_mail_documents,
)
from app.eds_documents import API, EdsProxy
from app.eds_projects import project_error
from app.errors import PlatformError, backend_unavailable
from app.refusal import name_current_step_holders
from app.schemas_eds_approvals import (
    MemoApprovalCard,
    MemoApprovalPage,
    MemoDecisionIn,
    QuoteApprovalCard,
    QuoteApprovalPage,
    QuoteDecisionIn,
    QuoteSendIn,
    RouteStatus,
    SigningApprovalPage,
    SigningDecisionIn,
    SigningDocument,
)
from app.schemas_eds_projects import FileGenerating

router = APIRouter(prefix="/eds", tags=["eds-approvals"])

QuoteReader = Annotated[Authed, Depends(require("eds.drafts", "read"))]
# Решает директор (`eds.drafts: full`) или заместитель на шаге замещаемого (СЦ-9, DECISIONS
# 2026-11-21 п. 2): у заместителя-менеджера раздел только на чтение. Каталог отсекает лишь роли
# без раздела; чей шаг и есть ли замещение, решает EDS (`access.acting_on_behalf`), чужому — 403.
QuoteDecider = QuoteReader
# Отправляет КП клиенту тот, у кого `quote.send` ERP — раздел «Клиенты» полный (C1-G-4, D17G-2);
# кому из них можно именно это КП (своя заявка или `quote.review`), решает ERP.
QuoteSender = Annotated[Authed, Depends(require("crm.clients", "full"))]
# Решение клиента по его подтверждению записывает тот, кто ведёт клиента (A1): раздел «Клиенты»
# полный; право `deal.manage` проверяет ERP.
QuoteClientRecorder = QuoteSender
MemoReader = Annotated[
    Authed, Depends(require_any(("eds.memo.approve", "read"), ("eds.memo.create", "read")))
]
# Решает директор (`eds.memo.approve`), бухгалтер на своём шаге (`eds.payments`) или заместитель
# на шаге замещаемого (СЦ-9): этих разделов у него может не быть. Чей шаг и есть ли замещение,
# знает EDS (чужому — 403).
MemoDecider = MemoReader
ApprovalId = Annotated[UUID, Path()]
Scope = Literal["mine", "all"]
Status = Annotated[list[RouteStatus] | None, Query(max_length=4)]


def _proxy(authed: Authed) -> EdsProxy:
    return EdsProxy(authed.call)


async def _decide(proxy: EdsProxy, approval_id: UUID, body: dict[str, Any]) -> Any:
    response = await proxy.raw("POST", f"{API}/approvals/{approval_id}/decision", json=body)
    if response.status_code != 200:
        raise decision_error(response)
    try:
        return response.json()
    except ValueError as exc:
        raise backend_unavailable("eds", "bad_response") from exc


# --- КП ------------------------------------------------------------------------------------------


@router.get("/quotes", response_model=QuoteApprovalPage, operation_id="listQuoteApprovals")
async def list_quotes(
    authed: QuoteReader,
    scope: Scope = "mine",
    status: Status = None,
    cursor: Annotated[str | None, Query(max_length=500)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> QuoteApprovalPage:
    return await quote_page(
        authed,
        _proxy(authed),
        mine=scope == "mine",
        status=list(dict.fromkeys(status or [])),
        cursor=cursor,
        limit=limit,
    )


# Раньше `/quotes/{ref:path}`: иначе адрес файла съел бы путь карточки по номеру.
@router.get(
    "/quotes/{id}/client-decision/evidence",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadQuoteClientDecisionEvidence",
)
async def download_quote_client_decision_evidence(id: ApprovalId, authed: QuoteReader) -> Response:
    """Файл подтверждения клиента потоком, всегда как вложение (тип не доверяется)."""
    proxy = _proxy(authed)
    path = await evidence_path(authed, proxy, str(id))
    upstream = await authed.call("erp", "GET", path, stream=True)
    if upstream.status_code != 200:
        try:
            await upstream.aread()
            raise project_error(upstream)
        finally:
            await upstream.aclose()
    headers = {
        "Content-Disposition": f'attachment; filename="client-confirmation-{id}"',
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    return FileStream(upstream, headers, "application/octet-stream")


@router.get(
    "/quotes/{id}/hand-over/file",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadQuoteHandOverFile",
)
async def download_quote_hand_over_file(id: ApprovalId, authed: QuoteReader) -> Response:
    """Файл «Передано клиенту» (скан, фото) потоком, всегда как вложение."""
    proxy = _proxy(authed)
    path = await evidence_path(authed, proxy, str(id), handed_over=True)
    upstream = await authed.call("erp", "GET", path, stream=True)
    if upstream.status_code != 200:
        try:
            await upstream.aread()
            raise project_error(upstream)
        finally:
            await upstream.aclose()
    headers = {
        "Content-Disposition": f'attachment; filename="handed-over-{id}"',
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    return FileStream(upstream, headers, "application/octet-stream")


@router.get(
    "/quotes/{id}/pdf",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/pdf": {}}}, 202: {"model": FileGenerating}},
    operation_id="downloadQuotePdf",
)
async def download_quote_pdf(id: ApprovalId, authed: QuoteReader) -> Response:
    """PDF КП потоком: отправленное — файл клиента, неотправленное — отрисовка «Проект»."""
    proxy = _proxy(authed)
    path, number = await quote_pdf_path(authed, proxy, str(id))
    upstream = await authed.call("erp", "GET", path, stream=True)
    if upstream.status_code == 202:
        try:
            await upstream.aread()
            retry = int(upstream.headers.get("retry-after", "2") or 2)
        finally:
            await upstream.aclose()
        return JSONResponse(
            {"detail": "GENERATING", "retry_after": retry},
            status_code=202,
            headers={"Retry-After": str(retry), "Cache-Control": "no-store"},
        )
    if upstream.status_code != 200:
        try:
            await upstream.aread()
            if upstream.status_code == 409:
                raise pdf_conflict(upstream)
            raise project_error(upstream)
        finally:
            await upstream.aclose()
    name = f"{(number or f'quote-{id}').replace('/', '-').replace(chr(92), '-')}.pdf"
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    return FileStream(upstream, headers, "application/pdf")


@router.get(
    "/quotes/{ref:path}",
    response_model=QuoteApprovalCard,
    response_model_exclude_unset=True,
    operation_id="getQuoteApproval",
)
async def get_quote(ref: str, authed: QuoteReader) -> QuoteApprovalCard:
    proxy = _proxy(authed)
    route_id = await quote_route_id(proxy, ref)
    return await quote_card(
        authed, proxy, await proxy.request("GET", f"{API}/approvals/{route_id}")
    )


async def _quote_route(proxy: EdsProxy, route_id: str) -> tuple[Any, Any]:
    """Маршрут КП для отказа «не ваш шаг»: адресата у КП нет."""
    return await proxy.request("GET", f"{API}/approvals/{route_id}"), None


async def _memo_route(proxy: EdsProxy, route_id: str) -> tuple[Any, Any]:
    """Маршрут служебки и её адресат: шаг 1 назначен адресату (`crm_user_id`), имя — в документе."""
    route = await proxy.request("GET", f"{API}/approvals/{route_id}")
    document_id = (
        (route.get("object") or {}).get("document_id") if isinstance(route, dict) else None
    )
    if not isinstance(document_id, str):
        return route, None
    doc = await proxy.request("GET", f"{API}/documents/{document_id}")
    return route, doc.get("addressee") if isinstance(doc, dict) else None


@router.post(
    "/quotes/{id}/decision",
    response_model=QuoteApprovalCard,
    response_model_exclude_unset=True,
    operation_id="decideQuoteApproval",
)
async def decide_quote(
    id: ApprovalId, body: QuoteDecisionIn, authed: QuoteDecider
) -> QuoteApprovalCard:
    proxy = _proxy(authed)
    if body.decision == "approve" and "email" in body.channels:
        # Документы товаров — вложениями в письмо автоотправки: ERP проверяет их ДО решения
        # (отказ — решения нет)
        await stage_mail_documents(authed, proxy, str(id), body.document_ids)
    try:
        route = await _decide(proxy, id, body.for_eds())
    except PlatformError as error:
        raise await name_current_step_holders(
            authed.call, error, lambda: _quote_route(proxy, str(id))
        ) from error
    return await quote_card(authed, proxy, route)


@router.post(
    "/quotes/{id}/send",
    response_model=QuoteApprovalCard,
    response_model_exclude_unset=True,
    operation_id="sendQuoteByChannel",
)
async def send_quote_by_channel(
    id: ApprovalId, body: QuoteSendIn, authed: QuoteSender
) -> QuoteApprovalCard:
    proxy = _proxy(authed)
    route = await send_quote(
        authed, proxy, str(id), body.channel, body.idempotency_key, body.document_ids
    )
    return await quote_card(authed, proxy, route)


@router.post(
    "/quotes/{id}/hand-over",
    response_model=QuoteApprovalCard,
    response_model_exclude_unset=True,
    operation_id="handOverQuoteToClient",
)
async def hand_over_quote_to_client(
    id: ApprovalId, request: Request, authed: QuoteSender
) -> QuoteApprovalCard:
    """«Передано клиенту» (КЛИЕНТ-ЗА-1): КП отдали вне системы; multipart до 20 МБ как есть."""
    content, content_type = await _scan_body(request)
    proxy = _proxy(authed)
    route = await hand_over_quote(authed, proxy, str(id), content, content_type)
    return await quote_card(authed, proxy, route)


@router.post(
    "/quotes/{id}/revoke-link",
    response_model=QuoteApprovalCard,
    response_model_exclude_unset=True,
    operation_id="revokeQuoteClientLink",
)
async def revoke_quote_client_link(id: ApprovalId, authed: QuoteSender) -> QuoteApprovalCard:
    """«Отозвать ссылку» на отправленное КП (ДК-1): ссылки клиента перестают открываться."""
    proxy = _proxy(authed)
    route = await revoke_client_link(authed, proxy, str(id))
    return await quote_card(authed, proxy, route)


@router.post(
    "/quotes/{id}/client-decision",
    response_model=QuoteApprovalCard,
    response_model_exclude_unset=True,
    operation_id="recordQuoteClientDecision",
)
async def record_quote_client_decision(
    id: ApprovalId, request: Request, authed: QuoteClientRecorder
) -> QuoteApprovalCard:
    """«Клиент принял / отклонил» по подтверждению клиента (A1): multipart до 20 МБ как есть."""
    content, content_type = await _scan_body(request)
    proxy = _proxy(authed)
    route = await record_client_decision(authed, proxy, str(id), content, content_type)
    return await quote_card(authed, proxy, route)


# --- служебные записки, заявления, отчёты ---------------------------------------------------------


# --- подпись коммерческих документов (SIGN-4) --------------------------------------


@router.get(
    "/signing-approvals", response_model=SigningApprovalPage, operation_id="listSigningApprovals"
)
async def list_signing(authed: MemoReader) -> SigningApprovalPage:
    return await signing_page(_proxy(authed))


@router.get(
    "/signing-approvals/{id}/document",
    response_model=SigningDocument,
    operation_id="getSigningDocument",
)
async def get_signing_document(id: ApprovalId, authed: MemoReader) -> SigningDocument:
    """CONTRACT-SIGN-1: кто клиент и что за документ ждёт визы или подписи."""
    return await signing_document(authed, _proxy(authed), str(id))


@router.get(
    "/signing-approvals/{id}/file",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/pdf": {}}}, 202: {"model": FileGenerating}},
    operation_id="downloadSigningDocument",
)
async def download_signing_document(id: ApprovalId, authed: MemoReader) -> Response:
    """PDF документа, который визируют или подписывают: участнику маршрута или читателю проектов
    (`eds.projects`); маршрут ещё раз проверяет EDS, документ — ERP."""
    path, kind, object_id = await signing_file_path(authed, _proxy(authed), str(id))
    upstream = await authed.call("erp", "GET", path, stream=True)
    if upstream.status_code == 202:
        try:
            await upstream.aread()
            retry = int(upstream.headers.get("retry-after", "2") or 2)
        finally:
            await upstream.aclose()
        return JSONResponse(
            {"detail": "GENERATING", "retry_after": retry},
            status_code=202,
            headers={"Retry-After": str(retry), "Cache-Control": "no-store"},
        )
    if upstream.status_code != 200:
        try:
            await upstream.aread()
            raise project_error(upstream)
        finally:
            await upstream.aclose()
    headers = {
        "Content-Disposition": f'attachment; filename="{kind}-{object_id}.pdf"',
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    return FileStream(upstream, headers, "application/pdf")


@router.post(
    "/signing-approvals/{id}/decision",
    status_code=204,
    operation_id="decideSigningApproval",
)
async def decide_signing(id: ApprovalId, body: SigningDecisionIn, authed: MemoReader) -> None:
    await _decide(_proxy(authed), id, body.for_eds())


@router.get("/memo-approvals", response_model=MemoApprovalPage, operation_id="listMemoApprovals")
async def list_memos(
    authed: MemoReader,
    scope: Scope = "mine",
    status: Status = None,
    cursor: Annotated[str | None, Query(max_length=500)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> MemoApprovalPage:
    return await memo_page(
        _proxy(authed),
        mine=scope == "mine",
        status=list(dict.fromkeys(status or [])),
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/memo-approvals/{ref:path}",
    response_model=MemoApprovalCard,
    operation_id="getMemoApproval",
)
async def get_memo(ref: str, authed: MemoReader) -> MemoApprovalCard:
    proxy = _proxy(authed)
    document_id = await memo_document_id(proxy, ref)
    return await memo_card(
        proxy, await proxy.request("GET", f"{API}/documents/{document_id}"), authed=authed
    )


@router.post(
    "/memo-approvals/{id}/decision",
    response_model=MemoApprovalCard,
    operation_id="decideMemoApproval",
)
async def decide_memo(
    id: ApprovalId, body: MemoDecisionIn, authed: MemoDecider
) -> MemoApprovalCard:
    proxy = _proxy(authed)
    try:
        approval = await _decide(proxy, id, body.for_eds())
    except PlatformError as error:
        raise await name_current_step_holders(
            authed.call, error, lambda: _memo_route(proxy, str(id))
        ) from error
    document_id = (
        (approval.get("object") or {}).get("document_id") if isinstance(approval, dict) else None
    )
    if not isinstance(document_id, str):
        raise not_found("Документ не найден.")
    return await memo_card(
        proxy,
        await proxy.request("GET", f"{API}/documents/{document_id}"),
        approval,
        authed=authed,
    )
