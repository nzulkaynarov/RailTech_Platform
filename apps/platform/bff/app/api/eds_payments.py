"""EDS · Счета и оплаты бухгалтера (контракт: tag `eds-payments`, 0.26.0; D2-4).

Счета, платёжки клиентов и подтверждение оплаты — ERP (`/finance/receivables/*`, права
`finance.invoice` и `finance.payment`
решает ERP); служебки к оплате и «Оплачено» — EDS (`payments.confirm`, шаг «Бухгалтер»). BFF
проверяет раздел каталога
`eds.payments` (чтение — менеджер, директор; действия — бухгалтер), вызывает домены токенами
сотрудника, собирает строки и
карточки и переводит ошибки доменов в формат `Error`. Повторное «Подтвердить оплату» с тем же
`Idempotency-Key` ERP отдаёт
прежним ответом; остаток и «сумма больше остатка» считает ERP.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from app.api.eds_documents import FileStream, _read_limited
from app.deal_number_live import with_live_deal_number
from app.deps import Authed, require
from app.eds_documents import API, EdsProxy
from app.eds_payments import (
    Receivables,
    build_board,
    card_out,
    load_memo,
    memo_card,
    memo_page,
    payments_error,
)
from app.errors import PlatformError
from app.refusal import name_current_step_holders
from app.schemas_eds_documents import EdsFile
from app.schemas_eds_payments import (
    InvoiceTab,
    MemoPayStatus,
    PaymentBoard,
    PaymentCard,
    PaymentConfirmIn,
    PaymentMemoCard,
    PaymentMemoPage,
    PaymentMemoPayIn,
)
from app.schemas_outbox import OutboxSendIn, OutboxWindow

router = APIRouter(prefix="/eds", tags=["eds-payments"])

Reader = Annotated[Authed, Depends(require("eds.payments", "read"))]
Writer = Annotated[Authed, Depends(require("eds.payments", "full"))]
InvoiceId = Annotated[int, Path(ge=1)]
ProofId = Annotated[int, Path(ge=1)]
MemoId = Annotated[UUID, Path()]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=8, max_length=128)]


def _proxy(authed: Authed) -> EdsProxy:
    return EdsProxy(authed.call)


def _multipart(request: Request) -> str:
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise PlatformError(
            "VALIDATION_FAILED",
            "Приложите файл к запросу.",
            status_code=422,
            details={"fields": ["file"], "reason": "multipart_required"},
        )
    return content_type


# --- служебки к оплате (EDS)
# --------------------------------------------------------------------------
# Маршруты `memos/*` объявлены раньше `{id}`: путь счёта — целое число, но порядок держит их
# независимыми.


@router.get("/payment-memos", response_model=PaymentMemoPage, operation_id="listPaymentMemos")
async def list_memos(
    authed: Reader,
    pay_status: Annotated[MemoPayStatus, Query(alias="status")] = "to_pay",
    cursor: Annotated[str | None, Query(max_length=2000)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PaymentMemoPage:
    params: dict[str, str | int] = {
        "kind": "memo",
        "status": "to_accountant" if pay_status == "to_pay" else "paid",
        "limit": limit,
    }
    if cursor:
        params["cursor"] = cursor
    return memo_page(await _proxy(authed).request("GET", f"{API}/documents", params=params))


@router.get("/payment-memos/{id}", response_model=PaymentMemoCard, operation_id="getPaymentMemo")
async def get_memo(id: MemoId, authed: Reader) -> PaymentMemoCard:
    return await load_memo(_proxy(authed), str(id), authed)


async def _memo_route(proxy: EdsProxy, document_id: str) -> tuple[Any, None]:
    """Маршрут служебки оплаты (шаги по праву, адресата нет): по нему отказ называет решающего."""
    doc = await proxy.request("GET", f"{API}/documents/{document_id}")
    approval_id = doc.get("approval_id") if isinstance(doc, dict) else None
    route = await proxy.request("GET", f"{API}/approvals/{approval_id}") if approval_id else None
    return route, None


@router.post(
    "/payment-memos/{id}/pay", response_model=PaymentMemoCard, operation_id="payPaymentMemo"
)
async def pay_memo(id: MemoId, body: PaymentMemoPayIn, authed: Writer) -> PaymentMemoCard:
    proxy = _proxy(authed)
    payload = {
        "paid_on": body.paid_on.isoformat(),
        "amount": {"amount": body.amount, "currency": body.currency},
        "receipt_file_id": body.receipt_file_id,
        "note": body.note,
    }
    try:
        paid = await proxy.request("POST", f"{API}/documents/{id}/payment", json=payload)
    except PlatformError as error:
        raise await name_current_step_holders(
            authed.call, error, lambda: _memo_route(proxy, str(id))
        ) from error
    return memo_card(await with_live_deal_number(authed, paid), None)


@router.post(
    "/payment-receipt-files",
    response_model=EdsFile,
    status_code=status.HTTP_201_CREATED,
    operation_id="uploadPaymentReceiptFile",
)
async def upload_receipt(request: Request, authed: Writer) -> EdsFile:
    content_type = _multipart(request)
    body = await _read_limited(request)
    return await _proxy(authed).model(
        EdsFile, "POST", f"{API}/files", expected=201, content=body, content_type=content_type
    )


# --- счета и оплаты (ERP)
# -----------------------------------------------------------------------------


# Порядок (Х-15б): `field` — по возрастанию, `-field` — по убыванию; поле только из списка.
INVOICE_SORT = r"^-?(number|client|amount|issued|due|status)$"


@router.get("/payments", response_model=PaymentBoard, operation_id="listPayments")
async def list_payments(
    authed: Reader,
    tab: InvoiceTab = "awaiting",
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    sort: Annotated[str | None, Query(pattern=INVOICE_SORT)] = None,
) -> PaymentBoard:
    return await build_board(authed, tab=tab, q=q, limit=limit, offset=offset, sort=sort)


@router.get("/payments/{id}", response_model=PaymentCard, operation_id="getPayment")
async def get_payment(id: InvoiceId, authed: Reader) -> PaymentCard:
    return await card_out(authed, await Receivables(authed).card(id))


@router.post("/payments/{id}/confirm", response_model=PaymentCard, operation_id="confirmPayment")
async def confirm_payment(
    id: InvoiceId, body: PaymentConfirmIn, authed: Writer, idempotency_key: IdemKey = None
) -> PaymentCard:
    payload = {
        "amount": body.amount,
        "paid_at": body.date.isoformat(),
        "reference": body.reference or "",
        "confirmation_id": body.proof_id,
        "other_payment": body.other_payment,
    }
    return await card_out(authed, await Receivables(authed).confirm(id, payload, idempotency_key))


@router.post(
    "/payments/{id}/proofs",
    response_model=PaymentCard,
    status_code=status.HTTP_201_CREATED,
    operation_id="attachPaymentProof",
)
async def attach_proof(id: InvoiceId, request: Request, authed: Writer) -> PaymentCard:
    content_type = _multipart(request)
    body = await _read_limited(request)
    return await card_out(authed, await Receivables(authed).attach_proof(id, body, content_type))


@router.get(
    "/payments/{id}/proofs/{proof_id}/file",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadPaymentProof",
)
async def download_proof(id: InvoiceId, proof_id: ProofId, authed: Reader) -> Response:
    response = await Receivables(authed).proof_file(id, proof_id)
    if response.status_code != 200:
        try:
            await response.aread()
            raise payments_error(response)
        finally:
            await response.aclose()
    disposition = response.headers.get("content-disposition")
    headers = {
        "Content-Disposition": disposition or "attachment",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    return FileStream(response, headers, "application/octet-stream")


@router.post("/payments/{id}/issue", response_model=PaymentCard, operation_id="issuePayment")
async def issue_payment(
    id: InvoiceId, authed: Writer, body: OutboxSendIn | None = None
) -> PaymentCard:
    """Выставить счёт; с `send_token` окна «Отправка» и отправить, иначе клиенту ничего."""
    token = body.send_token if body is not None else None
    return await card_out(authed, await Receivables(authed).issue(id, token))


@router.get(
    "/payments/{id}/send-window",
    response_model=OutboxWindow,
    operation_id="getPaymentSendWindow",
)
async def payment_send_window(id: InvoiceId, authed: Writer) -> OutboxWindow:
    return OutboxWindow.model_validate(await Receivables(authed).send_window(id))


@router.post("/payments/{id}/send", response_model=PaymentCard, operation_id="sendPayment")
async def send_payment(id: InvoiceId, body: OutboxSendIn, authed: Writer) -> PaymentCard:
    return await card_out(authed, await Receivables(authed).send(id, body.send_token))


@router.post(
    "/payments/{id}/request-payment-doc",
    response_model=PaymentCard,
    operation_id="requestPaymentDoc",
)
async def request_payment_doc(id: InvoiceId, authed: Writer) -> PaymentCard:
    return await card_out(authed, await Receivables(authed).request_doc(id))
