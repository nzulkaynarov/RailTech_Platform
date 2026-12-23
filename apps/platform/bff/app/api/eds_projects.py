"""EDS · Проекты: договор, акт, сканы (контракт: tag `eds-projects`, 0.26.0; D2-5).

BFF не решает: проект, статусы, действия и их допустимость, права `contract.manage`,
`contract.sign`, `fulfillment.act`, сигнатуру и размер скана проверяет ERP. Здесь — разделы
каталога (`eds.projects`: чтение видят менеджер, снабженец, гл. инженер, действия — директор и
бухгалтер), адресация по номеру ПР или id сделки, id документа только из карточки проекта,
перевод ошибок ERP в формат `Error`, поток файла и загрузка скана целиком до предела 20 МБ без
разбора multipart.
"""

import re
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.eds_documents import FileStream
from app.deps import Authed, require, require_any
from app.eds_projects import ErpProjects, project_error
from app.errors import PlatformError
from app.rbac import allows
from app.refusal import forbidden_for
from app.row_logos import attach_client_logos
from app.schemas_eds_projects import (
    ActActionIn,
    ContractActionIn,
    ContractRemarksRecordIn,
    DocumentClientLinks,
    FileGenerating,
    FileKind,
    FileVariant,
    InvoiceCancelIn,
    InvoiceCreateIn,
    ProjectCard,
    ProjectPage,
    ProjectSigners,
    ProjectSigningIn,
    ProjectStage,
)
from app.schemas_outbox import OutboxWindow

router = APIRouter(prefix="/eds", tags=["eds-projects"])

Reader = Annotated[Authed, Depends(require("eds.projects", "read"))]
Writer = Annotated[Authed, Depends(require("eds.projects", "full"))]
# ДОК-10: решает по отступлению держатель «Право» (`eds.visa.legal`); «Проекты» у юриста — полный.
# ДП-1: отвечать на замечания контрагента может и автор КП с «Проекты» — чтение; остальные действия
# по договору — только полный доступ (проверка в `contract_action`); вправе ли — решает ERP.
Decider = Annotated[
    Authed, Depends(require_any(("eds.projects", "read"), ("eds.visa.legal", "full")))
]
Ref = Annotated[str, Path(min_length=1, max_length=64)]

MAX_SCAN_BYTES = 20 * 1024 * 1024
# Файл до 20 МБ плюс поля формы и границы multipart.
MAX_BODY_BYTES = MAX_SCAN_BYTES + 64 * 1024


def _erp(authed: Authed) -> ErpProjects:
    return ErpProjects(authed.call, authed)


def _too_large() -> PlatformError:
    return PlatformError(
        "PAYLOAD_TOO_LARGE",
        "Скан больше 20 МБ.",
        status_code=413,
        details={"max_bytes": MAX_SCAN_BYTES},
    )


async def _scan_body(request: Request) -> tuple[bytes, str]:
    """Тело скана целиком до предела; multipart не разбирается, тип и сигнатуру смотрит ERP."""
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise PlatformError(
            "VALIDATION_FAILED",
            "Приложите скан к запросу.",
            status_code=422,
            details={"fields": ["file"], "reason": "multipart_required"},
        )
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _too_large()
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise _too_large()
    return bytes(body), content_type


_SAFE_EXTENSIONS = frozenset({"pdf", "jpg", "jpeg", "png", "webp", "docx", "xlsx"})
_ERP_DECIDES = frozenset({"decide_deviation", "remark_vote", "remark_decide"})


def _attachment_name(kind: str, doc_id: int, variant: str, upstream: httpx.Headers) -> str:
    """`attachment; filename="contract-12-scan.pdf"`; расширение — из белого списка."""
    given = upstream.get("content-disposition") or ""
    found = re.search(r'filename\*?=(?:UTF-8\'\')?"?[^";]*\.([A-Za-z0-9]{2,5})"?\s*(?:;|$)', given)
    ext = found.group(1).lower() if found else ""
    if ext not in _SAFE_EXTENSIONS:
        ext = "pdf" if variant == "pdf" else ""
    name = f"{kind}-{doc_id}-{variant}" + (f".{ext}" if ext else "")
    return f'attachment; filename="{name}"'


# --- список и карточка -------------------------------------------------------------------------


# Порядок (Х-15): `field` — по возрастанию, `-field` — по убыванию; поле только из списка.
PROJECT_SORT = r"^-?(number|client|step|due_date|responsible)$"


@router.get("/projects", response_model=ProjectPage, operation_id="listEdsProjects")
async def list_projects(
    authed: Reader,
    mine: bool = False,
    problems: bool = False,
    step: ProjectStage | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    sort: Annotated[str | None, Query(pattern=PROJECT_SORT)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> ProjectPage:
    params: dict[str, str | int] = {"limit": limit, "offset": offset}
    if sort:
        params["ordering"] = sort  # то же имя и знак `-`: белый список ERP повторяет этот
    if mine:
        params["mine"] = "true"
    if problems:
        params["problems"] = "true"
    if step:
        params["step"] = step
    text = (q or "").strip()
    if text:
        params["q"] = text  # номер сделки ERP ищет сам — по году и NNN, префикс не важен
    page = await _erp(authed).page(params)
    await attach_client_logos(authed, page.items)
    return page


@router.get("/projects/{ref}", response_model=ProjectCard, operation_id="getEdsProject")
async def get_project(ref: Ref, authed: Reader) -> ProjectCard:
    return await _erp(authed).card(ref)


# --- договор -----------------------------------------------------------------------------------


@router.post(
    "/projects/{ref}/contract/draft",
    response_model=ProjectCard,
    status_code=status.HTTP_201_CREATED,
    operation_id="createEdsProjectContract",
)
async def create_contract(ref: Ref, authed: Writer) -> ProjectCard:
    return await _erp(authed).create_contract(ref)


@router.post(
    "/projects/{ref}/contract", response_model=ProjectCard, operation_id="actEdsProjectContract"
)
async def contract_action(ref: Ref, body: ContractActionIn, authed: Decider) -> ProjectCard:
    # Решение «Право», ответ на замечания и решение директора: кто вправе — определяет ERP (права).
    if body.action not in _ERP_DECIDES and not allows(authed.access, "eds.projects", "full"):
        raise await forbidden_for(authed.call, "eds.projects", "full")
    return await _erp(authed).contract_action(ref, body)


@router.get(
    "/projects/{ref}/contract/send-window",
    response_model=OutboxWindow,
    operation_id="getEdsProjectContractSendWindow",
)
async def contract_send_window(ref: Ref, authed: Writer) -> OutboxWindow:
    return OutboxWindow.model_validate(await _erp(authed).contract_send_window(ref))


@router.post(
    "/projects/{ref}/contract/scan",
    response_model=ProjectCard,
    operation_id="scanEdsProjectContract",
)
async def contract_scan(ref: Ref, request: Request, authed: Writer) -> ProjectCard:
    content, content_type = await _scan_body(request)
    return await _erp(authed).contract_scan(ref, content, content_type)


@router.post(
    "/projects/{ref}/contract/remarks",
    response_model=ProjectCard,
    operation_id="recordEdsProjectContractRemarks",
)
async def record_contract_remarks(
    ref: Ref, body: ContractRemarksRecordIn, authed: Writer
) -> ProjectCard:
    """Замечания клиента без Кабинета к договору со слов (КЛИЕНТ-ЗАМЕЧАНИЯ).

    Право `contract.manage`, статус договора и «одни замечания на согласовании» проверяет ERP.
    """
    return await _erp(authed).record_remarks(ref, body)


@router.post(
    "/projects/{ref}/contract/remarks-file",
    response_model=ProjectCard,
    operation_id="uploadEdsProjectContractRemarksFile",
)
async def record_contract_remarks_file(ref: Ref, request: Request, authed: Writer) -> ProjectCard:
    """То же со своей редакцией клиента (DOCX или XLSX): multipart уходит в ERP как есть."""
    content, content_type = await _scan_body(request)
    return await _erp(authed).record_remarks_file(ref, content, content_type)


@router.post(
    "/projects/{ref}/signing", response_model=ProjectCard, operation_id="requestEdsProjectSigning"
)
async def request_signing(ref: Ref, body: ProjectSigningIn, authed: Writer) -> ProjectCard:
    return await _erp(authed).request_signing(
        ref, body.kind, body.document_id, body.signer_crm_user_id
    )


@router.get(
    "/projects/{ref}/contract/signers",
    response_model=ProjectSigners,
    operation_id="listEdsProjectContractSigners",
)
async def contract_signers(ref: Ref, authed: Writer) -> ProjectSigners:
    """Кто вправе подписать договор от нас (реестр); «вне системы» — без учётной записи."""
    return await _erp(authed).contract_signers(ref)


@router.post(
    "/projects/{ref}/contract/original",
    response_model=ProjectCard,
    operation_id="recordEdsProjectContractOriginal",
)
async def contract_original(ref: Ref, request: Request, authed: Writer) -> ProjectCard:
    """«Внести подписанный оригинал» (OBL-1): скан, подписант, дата — один multipart."""
    content, content_type = await _scan_body(request)
    return await _erp(authed).contract_original(ref, content, content_type)


# --- счёт --------------------------------------------------------------------------------------


@router.post(
    "/projects/{ref}/invoices/{invoice_id}/cancel",
    response_model=ProjectCard,
    operation_id="cancelEdsProjectInvoice",
)
async def cancel_invoice(
    ref: Ref,
    invoice_id: Annotated[int, Path(ge=1, le=2**31 - 1)],
    body: InvoiceCancelIn,
    authed: Writer,
) -> ProjectCard:
    """«Отменить счёт» (DOC-CANCEL): полный раздел; причина обязательна, оплаты и право — ERP."""
    return await _erp(authed).cancel_invoice(ref, invoice_id, body.reason)


@router.post(
    "/projects/{ref}/invoices",
    response_model=ProjectCard,
    operation_id="createEdsProjectInvoice",
)
async def create_invoice(ref: Ref, body: InvoiceCreateIn, authed: Writer) -> ProjectCard:
    """«Выставить счёт» вручную (DOC-CANCEL): сумма и назначение; НДС и номер — ERP."""
    return await _erp(authed).create_invoice(ref, body)


# --- акт ---------------------------------------------------------------------------------------


@router.get(
    "/projects/{ref}/act/send-window",
    response_model=OutboxWindow,
    operation_id="getEdsProjectActSendWindow",
)
async def act_send_window(ref: Ref, authed: Writer) -> OutboxWindow:
    return OutboxWindow.model_validate(await _erp(authed).act_send_window(ref))


@router.post("/projects/{ref}/act", response_model=ProjectCard, operation_id="actEdsProjectAct")
async def act_action(ref: Ref, body: ActActionIn, authed: Writer) -> ProjectCard:
    return await _erp(authed).act_action(ref, body)


@router.post(
    "/projects/{ref}/act/scan", response_model=ProjectCard, operation_id="scanEdsProjectAct"
)
async def act_scan(ref: Ref, request: Request, authed: Writer) -> ProjectCard:
    content, content_type = await _scan_body(request)
    return await _erp(authed).act_scan(ref, content, content_type)


@router.post(
    "/projects/{ref}/act/accepted", response_model=ProjectCard, operation_id="acceptEdsProjectAct"
)
async def act_accepted(ref: Ref, request: Request, authed: Writer) -> ProjectCard:
    """«Клиент принял» акт (КЛИЕНТ-ЗА-2): раздел — полный; право `fulfillment.act`,
    источник, заметку или скан решает ERP."""
    content, content_type = await _scan_body(request)
    return await _erp(authed).act_accepted(ref, content, content_type)


# --- ссылка клиента на документ в Кабинете (ДК-3б) ----------------------------------------------


@router.get(
    "/projects/{ref}/documents/{kind}/{doc_id}/client-links",
    response_model=DocumentClientLinks,
    operation_id="getEdsProjectDocumentClientLinks",
)
async def document_client_links(
    ref: Ref, kind: FileKind, doc_id: Annotated[int, Path(ge=1, le=2**31 - 1)], authed: Reader
) -> DocumentClientLinks:
    """Кому ушла ссылка на договор, счёт или акт и открывали ли её. Раздел — чтение; нет права
    отправлять этот документ (решает ERP) — список пуст, блок на экране скрыт."""
    return await _erp(authed).document_links(ref, kind, doc_id)


@router.post(
    "/projects/{ref}/documents/{kind}/{doc_id}/revoke-links",
    response_model=DocumentClientLinks,
    operation_id="revokeEdsProjectDocumentClientLinks",
)
async def revoke_document_client_links(
    ref: Ref, kind: FileKind, doc_id: Annotated[int, Path(ge=1, le=2**31 - 1)], authed: Reader
) -> DocumentClientLinks:
    """«Отозвать ссылку»: раздел — чтение, право отправлять документ и отзыв решает ERP (403)."""
    return await _erp(authed).revoke_document_links(ref, kind, doc_id)


# --- доставка клиенту (L0-1) ---------------------------------------------------------------------


@router.post(
    "/projects/{ref}/delivery", response_model=ProjectCard, operation_id="markEdsProjectDelivery"
)
async def mark_delivery(ref: Ref, request: Request, authed: Reader) -> ProjectCard:
    """«В пути» / «Доставлено»: раздел — чтение, право `fulfillment.manage` и переход решает ERP."""
    content, content_type = await _scan_body(request)
    return await _erp(authed).mark_delivery(ref, content, content_type)


@router.post(
    "/projects/{ref}/delivery/client",
    response_model=ProjectCard,
    operation_id="recordEdsProjectDeliveryClient",
)
async def record_delivery_client(ref: Ref, request: Request, authed: Reader) -> ProjectCard:
    """«Клиент принял» / «Претензия клиента» / «Претензия закрыта» (КЛИЕНТ-ЗА-2): раздел — чтение,
    право `fulfillment.manage`, источник и строки решает ERP."""
    content, content_type = await _scan_body(request)
    return await _erp(authed).client_delivery(ref, content, content_type)


@router.get(
    "/projects/{ref}/delivery/proof",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadEdsProjectDeliveryProof",
)
async def download_delivery_proof(ref: Ref, authed: Reader) -> Response:
    """Файл подтверждения доставки потоком, всегда как вложение (тип не доверяется)."""
    path = await _erp(authed).delivery_proof_path(ref)
    upstream = await authed.call("erp", "GET", path, stream=True)
    if upstream.status_code != 200:
        try:
            await upstream.aread()
            raise project_error(upstream)
        finally:
            await upstream.aclose()
    headers = {
        "Content-Disposition": 'attachment; filename="delivery-proof"',
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    return FileStream(upstream, headers, "application/octet-stream")


# --- файлы -------------------------------------------------------------------------------------


@router.get(
    "/projects/{ref}/files/{kind}/{doc_id}",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"application/pdf": {}, "application/octet-stream": {}}},
        202: {"model": FileGenerating},
    },
    operation_id="downloadEdsProjectFile",
)
async def download_file(
    ref: Ref,
    kind: FileKind,
    doc_id: Annotated[int, Path(ge=1, le=2**31 - 1)],
    authed: Reader,
    variant: Literal["pdf", "scan", "docx", "remark"] = "pdf",
) -> Response:
    variant_: FileVariant = variant
    erp = _erp(authed)
    path = await erp.file_path(ref, kind, doc_id, variant_)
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
    # Скан загрузил человек: тип не доверяется, файл скачивается, а не открывается.
    # Имя — своё (вид, id, вариант, расширение из белого списка), не из ответа ERP;
    # содержимое не исполняется: `sandbox`.
    headers = {
        "Content-Disposition": _attachment_name(kind, doc_id, variant_, upstream.headers),
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    media = "application/pdf" if variant_ == "pdf" else "application/octet-stream"
    return FileStream(upstream, headers, media)
