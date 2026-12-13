"""Admin · Компания: реквизиты, бланк и бренд, нумерация, условия КП, статьи расхода, шаблоны,
справочники, категории, платформенные настройки и курс USD→UZS своей компании в ERP (контракт 0.8.0,
0.13.0, tag `admin`).

BFF не решает: данные и права на операции — в ERP (`settings.edit`, `settings.charge_templates`,
администратор платформы для решений по запросам на категории и ставки НДС). BFF проверяет раздел
каталога `company.settings` (чтение — `GET` и предпросмотры, полный — изменения), находит id своей
компании по профилю сотрудника в ERP и вырезает поля маржи без права на группу `cost_margin`.
Логотипы передаются в ERP как есть (`multipart/form-data`, до 2 МБ).
"""

import re
from collections.abc import Mapping
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Path, Query, Request, Response, status

from app.clients.eds import eds_error
from app.clients.erp_company import ErpCompany, rows_of
from app.deps import Authed, require
from app.errors import PlatformError, backend_reason, backend_unavailable, from_backend
from app.schemas_company import (
    COST_MARGIN_GROUP,
    EDS_KINDS,
    KIND_TO_ERP,
    MARGIN_FIELDS,
    REFERENCE_PATH,
    TEMPLATE_KIND_TO_ERP,
    TICKET_KIND,
    BrandPreviewIn,
    BrandProfile,
    BrandProfileUpdate,
    CatalogCategory,
    CatalogCategoryIn,
    CatalogCategoryList,
    CatalogCategoryUpdate,
    CategoryRequest,
    CategoryRequestApproveIn,
    CategoryRequestList,
    CategoryRequestRejectIn,
    ChargeTemplate,
    ChargeTemplateIn,
    ChargeTemplateList,
    ChargeTemplateUpdate,
    ChargeTypeList,
    CompanyBankAccount,
    CompanyBankAccountIn,
    CompanyBankAccountList,
    CompanyBankAccountUpdate,
    CompanyProfile,
    CompanyProfileUpdate,
    DocumentPlaceholders,
    DocumentPreview,
    DocumentSample,
    DocumentSampleIn,
    DocumentTemplate,
    DocumentTemplateCopyIn,
    DocumentTemplateIn,
    DocumentTemplateList,
    DocumentTemplatePreviewIn,
    DocumentTemplateUpdate,
    EmailTemplate,
    EmailTemplateIn,
    EmailTemplateList,
    EmailTemplatePreview,
    EmailTemplateUpdate,
    FxRateIn,
    FxRateOverview,
    NumberingPreview,
    NumberingPreviewIn,
    NumberingScheme,
    NumberingUpdate,
    PlatformSettings,
    PlatformSettingsUpdate,
    QuoteDefaults,
    QuoteDefaultsUpdate,
    ReferenceItem,
    ReferenceItemIn,
    ReferenceItemList,
    ReferenceItemUpdate,
    ReferenceKind,
    RequestStatus,
    eds_labels,
    eds_preview,
    foreign_reference_fields,
    labels_to_erp,
    text,
    ticket_label,
    ticket_preview,
    to_bank_account,
    to_brand,
    to_category,
    to_category_request,
    to_charge_template,
    to_charge_type,
    to_company,
    to_document_template,
    to_email_template,
    to_fx_overview,
    to_numbering,
    to_numbering_preview,
    to_placeholders,
    to_platform_settings,
    to_quote_defaults,
    to_reference_item,
)

router = APIRouter(tags=["admin"])

Reader = Annotated[Authed, Depends(require("company.settings", "read"))]
Writer = Annotated[Authed, Depends(require("company.settings", "full"))]
ItemId = Annotated[str, Path(pattern=r"^[0-9]+$")]
Kind = Annotated[ReferenceKind, Path()]

MAX_LOGO_BYTES = 2 * 1024 * 1024
LOGO_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/svg+xml"})
# Заголовки части `logo` multipart: тип файла, который назвал браузер (содержимое проверяет ERP).
_LOGO_PART = re.compile(
    rb'content-disposition:[^\r\n]*name="logo"[^\r\n]*\r\n'
    rb"(?:[^\r\n]+\r\n)*?content-type:[ \t]*([^\r\n;]+)",
    re.IGNORECASE,
)
_PART_HEADERS_WINDOW = 4096
_MULTIPART_OVERHEAD = 64 * 1024  # границы и заголовки частей поверх файла


def _erp(authed: Authed) -> ErpCompany:
    return ErpCompany(authed.call)


def _bad_logo(reason: str) -> PlatformError:
    return PlatformError(
        "VALIDATION_FAILED",
        "Загрузите файл логотипа (PNG, JPEG, WebP или SVG) не больше 2 МБ.",
        status_code=422,
        details={"fields": ["logo"], "reason": reason},
    )


async def _multipart(request: Request) -> tuple[bytes, str]:
    """Тело загрузки логотипа целиком: BFF его не разбирает, а передаёт ERP."""
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise _bad_logo("multipart_required")
    limit = MAX_LOGO_BYTES + _MULTIPART_OVERHEAD
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise _bad_logo("file_too_large")
    body = await request.body()
    if len(body) > limit:
        raise _bad_logo("file_too_large")
    # Тип части `logo` — из её заголовков (начало тела); иначе ERP не вызывается.
    found = _LOGO_PART.search(body[:_PART_HEADERS_WINDOW])
    mime = found.group(1).strip().lower().decode("ascii", "ignore") if found else ""
    if mime not in LOGO_TYPES:
        raise _bad_logo("unsupported_type")
    return body, content_type


def _ids_to_erp(sent: dict[str, Any]) -> dict[str, Any]:
    """`parent_id` строкой -> `parent` числом ERP."""
    out = dict(sent)
    if "parent_id" in out:
        parent = out.pop("parent_id")
        out["parent"] = int(parent) if parent is not None else None
    return out


# --- реквизиты и логотип -----------------------------------------------------------------------


@router.get("/admin/company", response_model=CompanyProfile, operation_id="getCompany")
async def get_company(authed: Reader) -> CompanyProfile:
    erp = _erp(authed)
    return to_company(await erp.data("GET", await erp.company_path()))


@router.patch("/admin/company", response_model=CompanyProfile, operation_id="updateCompany")
async def update_company(body: CompanyProfileUpdate, authed: Writer) -> CompanyProfile:
    erp = _erp(authed)
    return to_company(await erp.data("PATCH", await erp.company_path(), json=body.sent()))


@router.post("/admin/company/logo", response_model=CompanyProfile, operation_id="uploadCompanyLogo")
async def upload_company_logo(request: Request, authed: Writer) -> CompanyProfile:
    content, content_type = await _multipart(request)
    erp = _erp(authed)
    response = await erp.request(
        "POST", await erp.company_path("upload-logo/"), content=content, content_type=content_type
    )
    return to_company(response.json())


def _logo_image(file: httpx.Response | None) -> Response:
    """Файл логотипа как есть и с защитными заголовками ERP (SVG не исполняет скрипты)."""
    if file is None:
        raise PlatformError("NOT_FOUND", "Логотипа нет.", status_code=404)
    return Response(
        content=file.content,
        media_type=file.headers["content-type"].split(";")[0].strip(),
        headers={
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        },
    )


@router.get(
    "/admin/company/logo/image", response_class=Response, operation_id="getCompanyLogoImage"
)
async def get_company_logo_image(authed: Reader) -> Response:
    erp = _erp(authed)
    raw = await erp.data("GET", await erp.company_path())
    return _logo_image(await erp.media(raw.get("logo")))


@router.delete(
    "/admin/company/logo", status_code=status.HTTP_204_NO_CONTENT, operation_id="deleteCompanyLogo"
)
async def delete_company_logo(authed: Writer) -> Response:
    erp = _erp(authed)
    await erp.request("DELETE", await erp.company_path("delete-logo/"))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- бланк и бренд -----------------------------------------------------------------------------


@router.get("/admin/company/brand", response_model=BrandProfile, operation_id="getBrandProfile")
async def get_brand_profile(authed: Reader) -> BrandProfile:
    erp = _erp(authed)
    return to_brand(await erp.data("GET", await erp.company_path("document-profile/")))


@router.patch(
    "/admin/company/brand", response_model=BrandProfile, operation_id="updateBrandProfile"
)
async def update_brand_profile(body: BrandProfileUpdate, authed: Writer) -> BrandProfile:
    erp = _erp(authed)
    path = await erp.company_path("document-profile/")
    return to_brand(await erp.data("PATCH", path, json=body.sent()))


@router.post(
    "/admin/company/brand/logo", response_model=BrandProfile, operation_id="uploadBrandLogo"
)
async def upload_brand_logo(request: Request, authed: Writer) -> BrandProfile:
    content, content_type = await _multipart(request)
    erp = _erp(authed)
    response = await erp.request(
        "POST",
        await erp.company_path("document-profile/upload-logo/"),
        content=content,
        content_type=content_type,
    )
    return to_brand(response.json())


@router.get(
    "/admin/company/brand/logo/image", response_class=Response, operation_id="getBrandLogoImage"
)
async def get_brand_logo_image(authed: Reader) -> Response:
    erp = _erp(authed)
    raw = await erp.data("GET", await erp.company_path("document-profile/"))
    return _logo_image(await erp.media(raw.get("logo_url") or raw.get("logo")))


@router.post(
    "/admin/company/brand/preview",
    response_model=DocumentPreview,
    response_model_exclude_none=True,
    operation_id="previewBrandDocument",
    deprecated=True,
    openapi_extra={"x-sunset": "2027-06-01"},
)
async def preview_brand_document(body: BrandPreviewIn, authed: Reader) -> DocumentPreview:
    erp = _erp(authed)
    payload: dict[str, Any] = {"doc_type": KIND_TO_ERP[body.kind]}
    if body.draft is not None:
        payload["draft"] = body.draft.sent()
    response = await erp.request(
        "POST", await erp.company_path("document-profile/preview/"), json=payload
    )
    return DocumentPreview(html=await erp.inline_logos(response.text))


# --- образец документа настоящим генератором (ДОК-14) -----------------------------------------

SampleId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


def _sample_of(raw: Any) -> DocumentSample:
    return DocumentSample(
        id=text(raw.get("id")),
        status=raw.get("status")
        if raw.get("status") in ("pending", "ready", "failed")
        else "failed",
        warnings=[text(w) for w in raw.get("warnings") or []] or None,
        failure_code=text(raw.get("failure_code")) or None,
    )


@router.post(
    "/admin/company/document-samples",
    response_model=DocumentSample,
    response_model_exclude_none=True,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="requestDocumentSample",
)
async def request_document_sample(body: DocumentSampleIn, authed: Reader) -> DocumentSample:
    """Образец в очередь ERP: бланк и текст — несохранённые, как на экране; PDF строит воркер."""
    payload: dict[str, Any] = {}
    if body.template_id is not None and body.body_html is None:
        # Шаблон из списка: тело и вид берёт BFF у ERP, а не присылает экран
        # (ШАБЛ-1: «Скачать PDF» из списка договоров).
        stored = await _erp(authed).data("GET", f"crm/document-templates/{body.template_id}/")
        key = {"uz": "body_html_uz", "en": "body_html_en"}.get(body.language or "", "body_html")
        payload["template_kind"] = text(stored.get("kind_code") or stored.get("kind"))
        payload["body_html"] = text(stored.get(key)) or text(stored.get("body_html"))
    if body.kind is not None:
        payload["kind"] = KIND_TO_ERP[body.kind]
    if body.template_kind is not None:
        payload["template_kind"] = TEMPLATE_KIND_TO_ERP[body.template_kind]
    if body.body_html is not None:
        payload["body_html"] = body.body_html
    if body.template_id is not None:
        payload["template_id"] = body.template_id
    if body.draft is not None:
        payload["draft"] = body.draft.sent()
    if body.language is not None:
        payload["language"] = body.language
    raw = await _erp(authed).data("POST", "crm/document-samples/", json=payload)
    return _sample_of(raw)


@router.get(
    "/admin/company/document-samples/{id}",
    response_model=DocumentSample,
    response_model_exclude_none=True,
    operation_id="getDocumentSample",
)
async def get_document_sample(id: SampleId, authed: Reader) -> DocumentSample:
    return _sample_of(await _erp(authed).data("GET", f"crm/document-samples/{id}/"))


@router.get(
    "/admin/company/document-samples/{id}/file",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
    operation_id="downloadDocumentSample",
)
async def download_document_sample(id: SampleId, authed: Reader) -> Response:
    response = await _erp(authed).request("GET", f"crm/document-samples/{id}/pdf/")
    return Response(
        content=response.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


# --- нумерация ---------------------------------------------------------------------------------


_EDS_LABELS = "/api/v1/numbering-labels"


async def _eds_labels(authed: Authed, method: str = "GET", **kw: Any) -> list[Any]:
    """Обозначения номеров документооборота (EDS, задача «Н2»): EDS отвечает ошибкой — она уходит
    сотруднику (`source = eds`)."""
    response = await authed.call("eds", method, _EDS_LABELS, **kw)
    if response.status_code != 200:
        raise eds_error(response)
    try:
        return eds_labels(response.json())
    except ValueError as exc:
        raise backend_unavailable("eds", "bad_response") from exc


_CRM_TICKET_LABEL = "/api/v1/staff-tickets/label"


async def _ticket_label(
    authed: Authed, method: str = "GET", *, strict: bool = False, **kw: Any
) -> tuple[str, str] | None:
    """Обозначение обращений (CRM, СЦ-5): (обозначение, образец).

    Чтение не ломает редактор: сотруднику без права CRM на обращения или при недоступной CRM поле
    «Обращение» просто пусто (`None`). Запись (`strict`) отдаёт ошибку CRM, для не-латиницы — 422
    с понятным текстом.
    """
    try:
        response = await authed.call("crm", method, _CRM_TICKET_LABEL, **kw)
    except PlatformError:
        if strict:
            raise
        return None
    if response.status_code == status.HTTP_200_OK:
        try:
            return ticket_label(response.json())
        except ValueError as exc:
            raise backend_unavailable("crm", "bad_response") from exc
    if not strict:
        return None
    if (
        response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        and backend_reason(response) == "ticket_label_invalid"
    ):
        raise PlatformError(
            "VALIDATION_FAILED",
            "Обозначение обращения: латиница и цифры, до 16 знаков.",
            status_code=422,
            source="crm",
            details={"fields": ["type_labels"], "reason": "ticket_label_invalid"},
        )
    raise from_backend("crm", response)


def _registry_changes(
    erp_scheme: Mapping[str, Any], labels: Mapping[str, str], templates: Mapping[str, str]
) -> dict[str, dict[str, str]]:
    """Что ERP (источник настройки реестра, SET-01) ещё не держит: форма сверяется с ERP, не с EDS —
    отказ ERP после приёма EDS не теряется, следующее сохранение досылает."""
    have_labels = erp_scheme.get("registry_labels") or {}
    have_templates = erp_scheme.get("registry_templates") or {}
    out: dict[str, dict[str, str]] = {}
    new_labels = {k: v.strip() for k, v in labels.items() if v.strip() != have_labels.get(k)}
    new_templates = {
        k: v.strip() for k, v in templates.items() if v.strip() != have_templates.get(k)
    }
    if new_labels:
        out["registry_labels"] = new_labels
    if new_templates:
        out["registry_templates"] = new_templates
    return out


def _with_eds(
    scheme: NumberingScheme, rows: list[Any], ticket: tuple[str, str] | None = None
) -> NumberingScheme:
    scheme.type_labels.update({kind: label for kind, label, _, _ in rows})
    # Шаблон номера правится только у вида `import` (ИМП-1): остальные виды EDS не отдают на правку.
    scheme.type_templates = {kind: template for kind, _, _, template in rows if kind == "import"}
    if ticket is not None:
        scheme.type_labels[TICKET_KIND] = ticket[0]
    return scheme


@router.get(
    "/admin/company/numbering", response_model=NumberingScheme, operation_id="getNumberingScheme"
)
async def get_numbering(authed: Reader) -> NumberingScheme:
    scheme = to_numbering(await _erp(authed).data("GET", "crm/numbering-scheme/"))
    return _with_eds(scheme, await _eds_labels(authed), await _ticket_label(authed))


@router.patch(
    "/admin/company/numbering", response_model=NumberingScheme, operation_id="updateNumberingScheme"
)
async def update_numbering(body: NumberingUpdate, authed: Writer) -> NumberingScheme:
    erp = _erp(authed)
    sent = body.sent()
    prefix = sent.pop("prefix", None)
    if prefix is not None:
        # Префикс — настройка компании в ERP (`doc_number_prefix`): с ним схема действует.
        await erp.data(
            "PATCH",
            await erp.company_path("settings/"),
            json={"doc_number_prefix": prefix.strip()},
        )
    eds_rows = None
    ticket = None
    templates: dict[str, str] = sent.pop("type_templates", None) or {}
    if templates and "type_labels" not in sent:
        sent["type_labels"] = {}  # шаблон уходит тем же вызовом EDS, что и обозначения
    if "type_labels" in sent:
        labels = sent.pop("type_labels")
        wanted = str(labels.get(TICKET_KIND) or "").strip()
        # Пустое и неизменное обозначение в CRM не отправляется: сохранение остальных обозначений
        # не зависит от права на обращения. Первым: CRM проверяет латиницу, отказ не оставляет
        # полсохранённого.
        if wanted:
            current = await _ticket_label(authed)
            if current is None or current[0] != wanted.upper():
                ticket = await _ticket_label(authed, "PUT", strict=True, json={"label": wanted})
        eds_part = {k: v for k, v in labels.items() if k in EDS_KINDS}
        if (
            eds_part or templates
        ):  # сначала EDS: отказ EDS (обозначение занято) не оставляет ERP наполовину сохранённым
            erp_now = await erp.data("GET", "crm/numbering-scheme/")
            eds_body: dict[str, Any] = {"labels": eds_part}
            if templates:
                eds_body["templates"] = templates
            eds_rows = await _eds_labels(authed, "PUT", json=eds_body)
            # SET-01: ERP — источник; ей досылается всё, чего у неё ещё нет (сравнение с ERP).
            sent.update(_registry_changes(erp_now, eds_part, templates))
        erp_part = labels_to_erp(labels)
        if erp_part:
            sent["type_labels"] = erp_part
    scheme = await erp.data("PATCH", "crm/numbering-scheme/", json=sent) if sent else None
    if scheme is None:
        scheme = await erp.data("GET", "crm/numbering-scheme/")
    return _with_eds(
        to_numbering(scheme),
        eds_rows if eds_rows is not None else await _eds_labels(authed),
        ticket or await _ticket_label(authed),
    )


@router.post(
    "/admin/company/numbering/preview",
    response_model=NumberingPreview,
    operation_id="previewNumbering",
)
async def preview_numbering(body: NumberingPreviewIn, authed: Reader) -> NumberingPreview:
    payload = body.model_dump(exclude_none=True)
    if "type_labels" in payload:
        payload["type_labels"] = labels_to_erp(payload["type_labels"])
    data = await _erp(authed).data("POST", "crm/numbering-scheme/preview/", json=payload)
    preview = to_numbering_preview(data)
    preview.items.extend(eds_preview(await _eds_labels(authed), body.type_labels))
    ticket = await _ticket_label(authed)
    if ticket is not None:
        preview.items.append(ticket_preview(*ticket, body.type_labels))
    return preview


# --- условия КП --------------------------------------------------------------------------------


@router.get(
    "/admin/company/quote-defaults",
    response_model=QuoteDefaults,
    response_model_exclude_unset=True,
    operation_id="getQuoteDefaults",
)
async def get_quote_defaults(authed: Reader) -> QuoteDefaults:
    erp = _erp(authed)
    raw = await erp.data("GET", await erp.company_path("settings/"))
    return to_quote_defaults(raw, authed.fields)


# Целевая маржа: 0…95 %, как `MARGIN_MAX` ERP (`crm/services/quotes/pricing.py`) и форма Платформы.
TARGET_MARGIN_MAX = 95
_NUMBER_FIELDS = (
    "target_margin_percent",
    "min_margin_percent",
    "price_rounding_step",
    "default_vat_rate",
    "default_offer_validity_days",
    "payment_terms_days",
    "default_warranty_months",
)


def _name_bad_number_field(error: PlatformError, sent: dict[str, Any]) -> None:
    """ERP отвечает `BAD_NUMBER` без поля: называем поле, чтобы форма подсветила именно его."""
    details = error.body.details
    if not details or details.get("reason") != "bad_number" or details.get("fields"):
        return
    target = sent.get("target_margin_percent", 0)
    try:
        target_bad = not 0 <= float(target) <= TARGET_MARGIN_MAX
    except (TypeError, ValueError):
        target_bad = True
    if "target_margin_percent" in sent and target_bad:
        details["fields"] = ["target_margin_percent"]
    elif named := [name for name in _NUMBER_FIELDS if name in sent]:
        details["fields"] = named


@router.patch(
    "/admin/company/quote-defaults",
    response_model=QuoteDefaults,
    response_model_exclude_unset=True,
    operation_id="updateQuoteDefaults",
)
async def update_quote_defaults(body: QuoteDefaultsUpdate, authed: Writer) -> QuoteDefaults:
    sent = body.sent()
    blocked = [name for name in MARGIN_FIELDS if name in sent]
    if blocked and COST_MARGIN_GROUP not in authed.fields:
        raise PlatformError(
            "FORBIDDEN",
            "Маржу в условиях КП меняют роли с правом видеть себестоимость и маржу.",
            status_code=403,
            details={
                "resource": "company.settings",
                "restricted": COST_MARGIN_GROUP,
                "fields": blocked,
            },
        )
    erp = _erp(authed)
    try:
        raw = await erp.data("PATCH", await erp.company_path("settings/"), json=sent)
    except PlatformError as error:
        _name_bad_number_field(error, sent)
        raise
    return to_quote_defaults(raw, authed.fields)


# --- банковские счета (решение владельца 2026-11-11) -------------------------------------------


@router.get(
    "/admin/company/bank-accounts",
    response_model=CompanyBankAccountList,
    operation_id="listCompanyBankAccounts",
)
async def list_company_bank_accounts(authed: Reader) -> CompanyBankAccountList:
    erp = _erp(authed)
    rows = rows_of(await erp.data("GET", await erp.company_path("bank-accounts/")))
    return CompanyBankAccountList(items=[to_bank_account(r) for r in rows])


@router.post(
    "/admin/company/bank-accounts",
    response_model=CompanyBankAccount,
    status_code=status.HTTP_201_CREATED,
    operation_id="createCompanyBankAccount",
)
async def create_company_bank_account(
    body: CompanyBankAccountIn, authed: Writer
) -> CompanyBankAccount:
    erp = _erp(authed)
    path = await erp.company_path("bank-accounts/")
    return to_bank_account(await erp.data("POST", path, json=body.sent()))


@router.patch(
    "/admin/company/bank-accounts/{id}",
    response_model=CompanyBankAccount,
    operation_id="updateCompanyBankAccount",
)
async def update_company_bank_account(
    id: ItemId, body: CompanyBankAccountUpdate, authed: Writer
) -> CompanyBankAccount:
    erp = _erp(authed)
    path = await erp.company_path(f"bank-accounts/{id}/")
    return to_bank_account(await erp.data("PATCH", path, json=body.sent()))


@router.delete(
    "/admin/company/bank-accounts/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteCompanyBankAccount",
)
async def delete_company_bank_account(id: ItemId, authed: Writer) -> Response:
    erp = _erp(authed)
    await erp.request("DELETE", await erp.company_path(f"bank-accounts/{id}/"))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- статьи расхода ----------------------------------------------------------------------------


@router.get(
    "/admin/company/charge-types", response_model=ChargeTypeList, operation_id="listChargeTypes"
)
async def list_charge_types(authed: Reader) -> ChargeTypeList:
    rows = await _erp(authed).pages("crm/charge-types/")
    return ChargeTypeList(items=[to_charge_type(r) for r in rows])


@router.get(
    "/admin/company/charge-templates",
    response_model=ChargeTemplateList,
    operation_id="listChargeTemplates",
)
async def list_charge_templates(authed: Reader) -> ChargeTemplateList:
    rows = await _erp(authed).pages("crm/charge-templates/")
    return ChargeTemplateList(items=[to_charge_template(r) for r in rows])


@router.post(
    "/admin/company/charge-templates",
    response_model=ChargeTemplate,
    status_code=status.HTTP_201_CREATED,
    operation_id="createChargeTemplate",
)
async def create_charge_template(body: ChargeTemplateIn, authed: Writer) -> ChargeTemplate:
    raw = await _erp(authed).data("POST", "crm/charge-templates/", json=body.sent())
    return to_charge_template(raw)


@router.patch(
    "/admin/company/charge-templates/{id}",
    response_model=ChargeTemplate,
    operation_id="updateChargeTemplate",
)
async def update_charge_template(
    id: ItemId, body: ChargeTemplateUpdate, authed: Writer
) -> ChargeTemplate:
    raw = await _erp(authed).data("PATCH", f"crm/charge-templates/{id}/", json=body.sent())
    return to_charge_template(raw)


@router.delete(
    "/admin/company/charge-templates/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteChargeTemplate",
)
async def delete_charge_template(id: ItemId, authed: Writer) -> Response:
    await _erp(authed).request("DELETE", f"crm/charge-templates/{id}/")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- шаблоны документов ------------------------------------------------------------------------


@router.get(
    "/admin/company/document-templates",
    response_model=DocumentTemplateList,
    operation_id="listDocumentTemplates",
)
async def list_document_templates(authed: Reader) -> DocumentTemplateList:
    rows = await _erp(authed).pages("crm/document-templates/")
    return DocumentTemplateList(items=[to_document_template(r) for r in rows])


@router.post(
    "/admin/company/document-templates",
    response_model=DocumentTemplate,
    status_code=status.HTTP_201_CREATED,
    operation_id="createDocumentTemplate",
)
async def create_document_template(body: DocumentTemplateIn, authed: Writer) -> DocumentTemplate:
    raw = await _erp(authed).data("POST", "crm/document-templates/", json=body.sent())
    return to_document_template(raw)


@router.get(
    "/admin/company/document-templates/placeholders",
    response_model=DocumentPlaceholders,
    operation_id="getDocumentPlaceholders",
)
async def get_document_placeholders(authed: Reader) -> DocumentPlaceholders:
    return to_placeholders(await _erp(authed).data("GET", "crm/document-templates/placeholders/"))


@router.post(
    "/admin/company/document-templates/preview",
    response_model=DocumentPreview,
    response_model_exclude_none=True,
    operation_id="previewDocumentTemplate",
    deprecated=True,
    openapi_extra={"x-sunset": "2027-06-01"},
)
async def preview_document_template(
    body: DocumentTemplatePreviewIn, authed: Reader
) -> DocumentPreview:
    raw = await _erp(authed).data(
        "POST",
        "crm/document-templates/preview/",
        json={
            "body_html": body.body_html,
            **({"kind": TEMPLATE_KIND_TO_ERP[body.kind]} if body.kind else {}),
        },
    )
    warnings = [text(w) for w in raw.get("warnings") or []]
    erp = _erp(authed)
    html = await erp.inline_logos(text(raw.get("document_html")) or text(raw.get("rendered_html")))
    return DocumentPreview(html=html, warnings=warnings or None)


@router.patch(
    "/admin/company/document-templates/{id}",
    response_model=DocumentTemplate,
    operation_id="updateDocumentTemplate",
)
async def update_document_template(
    id: ItemId, body: DocumentTemplateUpdate, authed: Writer
) -> DocumentTemplate:
    raw = await _erp(authed).data("PATCH", f"crm/document-templates/{id}/", json=body.sent())
    return to_document_template(raw)


@router.delete(
    "/admin/company/document-templates/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteDocumentTemplate",
)
async def delete_document_template(id: ItemId, authed: Writer) -> Response:
    await _erp(authed).request("DELETE", f"crm/document-templates/{id}/")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/admin/company/document-templates/{id}/copy",
    response_model=DocumentTemplate,
    operation_id="copyDocumentTemplate",
)
async def copy_document_template(
    id: ItemId, body: DocumentTemplateCopyIn, authed: Writer
) -> DocumentTemplate:
    raw = await _erp(authed).data(
        "POST", f"crm/document-templates/{id}/copy/", json={"name": body.name}
    )
    return to_document_template(raw)


# --- шаблоны писем -----------------------------------------------------------------------------


@router.get(
    "/admin/company/email-templates",
    response_model=EmailTemplateList,
    response_model_exclude_unset=True,
    operation_id="listEmailTemplates",
)
async def list_email_templates(authed: Reader) -> EmailTemplateList:
    rows = await _erp(authed).pages("settings/email-templates/")
    return EmailTemplateList(items=[to_email_template(r) for r in rows])


@router.post(
    "/admin/company/email-templates",
    response_model=EmailTemplate,
    response_model_exclude_unset=True,
    status_code=status.HTTP_201_CREATED,
    operation_id="createEmailTemplate",
)
async def create_email_template(body: EmailTemplateIn, authed: Writer) -> EmailTemplate:
    raw = await _erp(authed).data(
        "POST", "settings/email-templates/", json=body.model_dump(exclude_none=True)
    )
    return to_email_template(raw)


@router.patch(
    "/admin/company/email-templates/{id}",
    response_model=EmailTemplate,
    response_model_exclude_unset=True,
    operation_id="updateEmailTemplate",
)
async def update_email_template(
    id: ItemId, body: EmailTemplateUpdate, authed: Writer
) -> EmailTemplate:
    raw = await _erp(authed).data("PATCH", f"settings/email-templates/{id}/", json=body.sent())
    return to_email_template(raw)


@router.delete(
    "/admin/company/email-templates/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteEmailTemplate",
)
async def delete_email_template(id: ItemId, authed: Writer) -> Response:
    await _erp(authed).request("DELETE", f"settings/email-templates/{id}/")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/admin/company/email-templates/{id}/preview",
    response_model=EmailTemplatePreview,
    operation_id="previewEmailTemplate",
)
async def preview_email_template(id: ItemId, authed: Reader) -> EmailTemplatePreview:
    raw = await _erp(authed).data("POST", f"settings/email-templates/{id}/preview/", json={})
    return EmailTemplatePreview(
        subject=text(raw.get("subject")),
        text_body=text(raw.get("text_body")),
        html_body=text(raw.get("html_body")),
    )


# --- справочники -------------------------------------------------------------------------------


def _reference_payload(kind: str, sent: dict[str, Any]) -> dict[str, Any]:
    foreign = foreign_reference_fields(kind, sent)
    if foreign:
        raise PlatformError(
            "VALIDATION_FAILED",
            "Проверьте заполнение полей.",
            status_code=422,
            details={"fields": foreign, "reason": "field_not_in_reference"},
        )
    return sent


@router.get(
    "/admin/company/reference/{kind}",
    response_model=ReferenceItemList,
    response_model_exclude_unset=True,
    operation_id="listReferenceItems",
)
async def list_reference_items(kind: Kind, authed: Reader) -> ReferenceItemList:
    rows = await _erp(authed).pages(REFERENCE_PATH[kind], {"include_inactive": "1"})
    return ReferenceItemList(items=[to_reference_item(kind, r) for r in rows])


@router.post(
    "/admin/company/reference/{kind}",
    response_model=ReferenceItem,
    response_model_exclude_unset=True,
    status_code=status.HTTP_201_CREATED,
    operation_id="createReferenceItem",
)
async def create_reference_item(kind: Kind, body: ReferenceItemIn, authed: Writer) -> ReferenceItem:
    payload = _reference_payload(kind, {k: v for k, v in body.sent().items() if v is not None})
    raw = await _erp(authed).data("POST", REFERENCE_PATH[kind], json=payload)
    return to_reference_item(kind, raw)


@router.patch(
    "/admin/company/reference/{kind}/{id}",
    response_model=ReferenceItem,
    response_model_exclude_unset=True,
    operation_id="updateReferenceItem",
)
async def update_reference_item(
    kind: Kind, id: ItemId, body: ReferenceItemUpdate, authed: Writer
) -> ReferenceItem:
    payload = _reference_payload(kind, body.sent())
    raw = await _erp(authed).data("PATCH", f"{REFERENCE_PATH[kind]}{id}/", json=payload)
    return to_reference_item(kind, raw)


@router.delete(
    "/admin/company/reference/{kind}/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteReferenceItem",
)
async def delete_reference_item(kind: Kind, id: ItemId, authed: Writer) -> Response:
    await _erp(authed).request("DELETE", f"{REFERENCE_PATH[kind]}{id}/")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- категории каталога и запросы на них -------------------------------------------------------


@router.get(
    "/admin/company/categories",
    response_model=CatalogCategoryList,
    operation_id="listCatalogCategories",
)
async def list_categories(authed: Reader) -> CatalogCategoryList:
    rows = await _erp(authed).pages("catalog/categories/")
    return CatalogCategoryList(items=[to_category(r) for r in rows])


@router.post(
    "/admin/company/categories",
    response_model=CatalogCategory,
    status_code=status.HTTP_201_CREATED,
    operation_id="createCatalogCategory",
)
async def create_category(body: CatalogCategoryIn, authed: Writer) -> CatalogCategory:
    raw = await _erp(authed).data(
        "POST", "catalog/categories/", json=_ids_to_erp(body.model_dump())
    )
    return to_category(raw)


@router.patch(
    "/admin/company/categories/{id}",
    response_model=CatalogCategory,
    operation_id="updateCatalogCategory",
)
async def update_category(
    id: ItemId, body: CatalogCategoryUpdate, authed: Writer
) -> CatalogCategory:
    raw = await _erp(authed).data(
        "PATCH", f"catalog/categories/{id}/", json=_ids_to_erp(body.sent())
    )
    return to_category(raw)


@router.delete(
    "/admin/company/categories/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteCatalogCategory",
)
async def delete_category(id: ItemId, authed: Writer) -> Response:
    await _erp(authed).request("DELETE", f"catalog/categories/{id}/")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/admin/company/category-requests",
    response_model=CategoryRequestList,
    response_model_exclude_unset=True,
    operation_id="listCategoryRequests",
)
async def list_category_requests(
    authed: Reader, status_filter: Annotated[RequestStatus | None, Query(alias="status")] = None
) -> CategoryRequestList:
    params = {"status": status_filter.upper()} if status_filter else None
    rows = await _erp(authed).pages("catalog/category-requests/", params)
    return CategoryRequestList(items=[to_category_request(r) for r in rows])


@router.post(
    "/admin/company/category-requests/{id}/approve",
    response_model=CategoryRequest,
    response_model_exclude_unset=True,
    operation_id="approveCategoryRequest",
)
async def approve_category_request(
    id: ItemId, body: CategoryRequestApproveIn, authed: Writer
) -> CategoryRequest:
    raw = await _erp(authed).data(
        "POST", f"catalog/category-requests/{id}/approve/", json={"category": int(body.category_id)}
    )
    return to_category_request(raw)


@router.post(
    "/admin/company/category-requests/{id}/reject",
    response_model=CategoryRequest,
    response_model_exclude_unset=True,
    operation_id="rejectCategoryRequest",
)
async def reject_category_request(
    id: ItemId, body: CategoryRequestRejectIn, authed: Writer
) -> CategoryRequest:
    raw = await _erp(authed).data(
        "POST", f"catalog/category-requests/{id}/reject/", json={"reason": body.reason.strip()}
    )
    return to_category_request(raw)


# --- платформенные настройки -------------------------------------------------------------------


@router.get(
    "/admin/company/platform-settings",
    response_model=PlatformSettings,
    operation_id="getPlatformSettings",
)
async def get_platform_settings(authed: Reader) -> PlatformSettings:
    return to_platform_settings(await _erp(authed).data("GET", "system-settings/"))


@router.patch(
    "/admin/company/platform-settings",
    response_model=PlatformSettings,
    operation_id="updatePlatformSettings",
)
async def update_platform_settings(
    body: PlatformSettingsUpdate, authed: Writer
) -> PlatformSettings:
    raw = await _erp(authed).data("PATCH", "system-settings/", json=body.sent())
    return to_platform_settings(raw)


# --- курс USD→UZS: ручной ввод и журнал (W13C-F6) ----------------------------------------------

FX_JOURNAL_LIMIT = 20


async def _fx_overview(erp: ErpCompany, currency: str = "USD") -> FxRateOverview:
    current = await erp.data("GET", "exchange-rates/current/", params={"currency": currency})
    journal: Any = []
    available = True
    try:
        journal = await erp.data(
            "GET",
            "exchange-rates/journal/",
            params={"currency": currency, "limit": FX_JOURNAL_LIMIT},
        )
    except PlatformError as error:
        # Журнал с именами и почтой коллег ERP отдаёт только с `settings.edit` (W15-H8).
        # Директор читает раздел «Компания» без этого права: курс виден, журнала нет.
        if error.status_code != 403:
            raise
        available = False
    return to_fx_overview(
        current if isinstance(current, dict) else {},
        [row for row in journal if isinstance(row, dict)] if isinstance(journal, list) else [],
        journal_available=available,
    )


@router.get("/admin/company/fx-rate", response_model=FxRateOverview, operation_id="getFxRate")
async def get_fx_rate(
    authed: Reader,
    currency: Annotated[str, Query(pattern=r"^[A-Z]{3}$")] = "USD",
) -> FxRateOverview:
    return await _fx_overview(_erp(authed), currency)


@router.post(
    "/admin/company/fx-rate",
    response_model=FxRateOverview,
    status_code=status.HTTP_201_CREATED,
    operation_id="createFxRate",
)
async def create_fx_rate(body: FxRateIn, authed: Writer) -> FxRateOverview:
    erp = _erp(authed)
    await erp.request("POST", "exchange-rates/manual/", json=body.to_erp())
    return await _fx_overview(erp, body.currency)
