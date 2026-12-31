"""Расчёт · Номенклатура и поставщики, бригады, запросы на категории и справочники (контракт: тег
`erp-catalog`, 0.26.0; D2-3).

BFF проксирует к ERP с токеном сотрудника (`catalog/items|suppliers|brigades`, `catalog/category-
requests`, `master-data/hs-codes`, `catalog/manufacturers`, `exchange-rates`) и проверяет раздел
каталога `erp.stock` (чтение — `read`, изменения — `full`). Права на операцию решает ERP
(`catalog.manage`, `supply.manage`). Закрытые поля режут оба: цену закупки в предложениях — без
поля `supplier_prices`, ставку бригады — без `cost_margin` и без раздела `erp.calc.services`; ERP
отдаёт `null`, BFF вырезает ещё раз (администратор ERP видит всё, а роль «Администратор» — нет)."""

import asyncio
import re
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.clients.erp_company import ErpCompany
from app.deps import Authed, require
from app.errors import PlatformError
from app.rbac import allows
from app.schemas_company import (
    CategoryRequest,
    CategoryRequestList,
    RequestStatus,
    ident,
    opt_ident,
    text,
    to_category_request,
)
from app.schemas_dictionaries import localized
from app.schemas_erp_catalog import (
    KIND_CODE,
    Brigade,
    BrigadeCreate,
    BrigadePage,
    BrigadeUpdate,
    CategoryProposalIn,
    CountryRef,
    DeliveryBasisRef,
    DocumentKindRef,
    ExchangeRatePage,
    HsCode,
    HsCodeCreate,
    HsCodePage,
    HsCodeUpdate,
    ItemBulkIds,
    ItemBulkResult,
    ItemCreate,
    ItemDetail,
    ItemMerge,
    ItemPage,
    ItemReturn,
    ItemUpdate,
    LookupCategory,
    LookupCurrency,
    Lookups,
    Manufacturer,
    ManufacturerCreate,
    ManufacturerPage,
    ManufacturerUpdate,
    MxikPage,
    Offer,
    OfferConfirmIn,
    OfferConfirmResult,
    OfferCreate,
    OfferHistory,
    OfferUpdate,
    ReviewBulkCategory,
    ReviewBulkResult,
    ReviewBulkReturn,
    ReviewDecisionPreview,
    ReviewDecisionPreviewIn,
    ReviewScope,
    SupplierCreate,
    SupplierDetail,
    SupplierPage,
    SupplierUpdate,
    Unit,
    item_to_erp,
    manufacturer_to_erp,
    offer_create_to_erp,
    proposal_to_erp,
    rows_of,
    supplier_to_erp,
    to_brigade,
    to_brigade_page,
    to_hs,
    to_hs_page,
    to_item_bulk,
    to_item_detail,
    to_item_page,
    to_manufacturer,
    to_manufacturer_page,
    to_mxik_page,
    to_offer,
    to_offer_history,
    to_rate_page,
    to_review_bulk,
    to_review_preview,
    to_review_scope,
    to_supplier_detail,
    to_supplier_page,
)

router = APIRouter(tags=["erp-catalog"])
log = structlog.get_logger()
_KIND_CODE = re.compile(KIND_CODE)

Reader = Annotated[Authed, Depends(require("erp.stock", "read"))]
Writer = Annotated[Authed, Depends(require("erp.stock", "full"))]
ItemId = Annotated[str, Path(pattern=r"^[0-9]+$")]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Search = Annotated[str | None, Query(max_length=200)]
TestScope = Annotated[
    Literal["only", "all"] | None,
    Query(description="ТЕСТ-1: без параметра тестовых компаний нет; only — только они; all — все"),
]
ItemKindQuery = Annotated[
    str | None,
    Query(pattern=r"^(stock|on_order|service_fixed|service_milestones|service_time)$"),
]


def _erp(authed: Authed) -> ErpCompany:
    return ErpCompany(authed.call)


def show_prices(authed: Authed) -> bool:
    """Цена закупки: поле `supplier_prices` хотя бы у одной роли сотрудника."""
    return "supplier_prices" in authed.fields


def show_rates(authed: Authed) -> bool:
    """Ставка бригады: `cost_margin` или зона услуг расчёта (гл. инженер)."""
    return "cost_margin" in authed.fields or allows(authed.access, "erp.calc.services", "read")


def _params(**values: Any) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v not in (None, "")}


# --- справочники для форм ---------------------------------------------------------------------


def _kind_code_ok(code: Any) -> bool:
    """Вид с кодом вне шаблона контракта в справочник форм не попадает, остальные списки целы."""
    if isinstance(code, str) and _KIND_CODE.match(code):
        return True
    log.warning("document_kind_skipped", code=code)
    return False


@router.get("/erp/catalog/lookups", response_model=Lookups, operation_id="getCatalogLookups")
async def get_lookups(authed: Reader) -> Lookups:
    erp = _erp(authed)
    units, categories, currencies, countries, bases, kinds = await asyncio.gather(
        erp.pages("master-data/units/"),
        erp.pages("catalog/categories/"),
        erp.pages("master-data/currencies/"),
        erp.pages("master-data/countries/"),
        erp.pages("master-data/delivery-basis/"),
        erp.pages("catalog/document-kinds/"),
    )
    return Lookups(
        units=[
            Unit(id=ident(u.get("id")), code=text(u.get("code")), name=text(u.get("name")))
            for u in units
        ],
        categories=[
            LookupCategory(
                id=ident(c.get("id")),
                name=text(c.get("name")),
                parent_id=opt_ident(c.get("parent")),
            )
            for c in categories
        ],
        currencies=[
            LookupCurrency(code=text(c.get("code")), symbol=text(c.get("symbol")))
            for c in currencies
        ],
        countries=[
            CountryRef(id=ident(c.get("id")), name=text(c.get("name")), names=localized(c))
            for c in countries
        ],
        delivery_bases=[
            DeliveryBasisRef(code=text(b.get("code")), name=text(b.get("name")))
            for b in bases
            if b.get("code")
        ],
        document_kinds=[
            DocumentKindRef(
                code=text(k.get("code")),
                name=text(k.get("name")),
                names=localized(k),
                has_validity=bool(k.get("has_validity")),
                client_visible_default=bool(k.get("client_visible_default")),
            )
            for k in kinds
            if _kind_code_ok(k.get("code"))
        ],
    )


# --- позиции -----------------------------------------------------------------------------------


# Порядок (Х-15): `field` по возрастанию, `-field` по убыванию; поле только из белого списка ERP
# (`ordering_terms` общего списка позиций): цену и другие закрытые поля сортировкой не раскрыть.
ITEM_SORT = r"^-?(name|sku|created_at|updated_at)$"


@router.get("/erp/catalog/items", response_model=ItemPage, operation_id="listCatalogItems")
async def list_items(
    authed: Reader,
    q: Search = None,
    kind: ItemKindQuery = None,
    category_id: Annotated[str | None, Query(pattern=r"^[0-9]+$")] = None,
    proposals: Annotated[str | None, Query(pattern=r"^pending$")] = None,
    review: Annotated[str | None, Query(pattern=r"^(waiting|requests)$")] = None,
    partner_id: Annotated[str | None, Query(pattern=r"^[0-9]+$")] = None,
    status: Annotated[str | None, Query(pattern=r"^archived$")] = None,
    sort: Annotated[str | None, Query(pattern=ITEM_SORT)] = None,
    page: Page = 1,
    page_size: PageSize = 25,
) -> ItemPage:
    data = await _erp(authed).data(
        "GET",
        "catalog/items/",
        params=_params(
            q=q,
            kind=kind,
            category=category_id,
            proposals=proposals,
            review=review,
            partner=partner_id,
            status=status,
            ordering=sort,
            page=page,
            page_size=page_size,
        ),
    )
    return to_item_page(data, page, page_size)


@router.post(
    "/erp/catalog/items",
    response_model=ItemDetail,
    status_code=status.HTTP_201_CREATED,
    operation_id="createCatalogItem",
)
async def create_item(body: ItemCreate, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", "catalog/items/", json=item_to_erp(body.sent()))
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.get("/erp/catalog/items/{id}", response_model=ItemDetail, operation_id="getCatalogItem")
async def get_item(id: ItemId, authed: Reader) -> ItemDetail:
    raw = await _erp(authed).data("GET", f"catalog/items/{id}/")
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.patch(
    "/erp/catalog/items/{id}", response_model=ItemDetail, operation_id="updateCatalogItem"
)
async def update_item(id: ItemId, body: ItemUpdate, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("PATCH", f"catalog/items/{id}/", json=item_to_erp(body.sent()))
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.post(
    "/erp/catalog/items/{id}/publish",
    response_model=ItemDetail,
    operation_id="publishCatalogItem",
)
async def publish_item(id: ItemId, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", f"catalog/items/{id}/publish/")
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.post(
    "/erp/catalog/items/{id}/unpublish",
    response_model=ItemDetail,
    operation_id="unpublishCatalogItem",
)
async def unpublish_item(id: ItemId, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", f"catalog/items/{id}/unpublish/")
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.post(
    "/erp/catalog/items/{id}/archive",
    response_model=ItemDetail,
    operation_id="archiveCatalogItem",
)
async def archive_item(id: ItemId, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", f"catalog/items/{id}/archive/")
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.post(
    "/erp/catalog/items/{id}/restore",
    response_model=ItemDetail,
    operation_id="restoreCatalogItem",
)
async def restore_item(id: ItemId, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", f"catalog/items/{id}/restore/")
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.delete(
    "/erp/catalog/items/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    operation_id="deleteCatalogItem",
)
async def delete_item(id: ItemId, authed: Writer) -> Response:
    await _erp(authed).request("DELETE", f"catalog/items/{id}/")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/erp/catalog/items/bulk-archive",
    response_model=ItemBulkResult,
    operation_id="bulkArchiveCatalogItems",
)
async def bulk_archive_items(body: ItemBulkIds, authed: Writer) -> ItemBulkResult:
    raw = await _erp(authed).data("POST", "catalog/items/bulk-archive/", json=body.sent())
    return to_item_bulk(raw)


@router.post(
    "/erp/catalog/items/bulk-restore",
    response_model=ItemBulkResult,
    operation_id="bulkRestoreCatalogItems",
)
async def bulk_restore_items(body: ItemBulkIds, authed: Writer) -> ItemBulkResult:
    raw = await _erp(authed).data("POST", "catalog/items/bulk-restore/", json=body.sent())
    return to_item_bulk(raw)


# Пакет идёт по карточкам с теми же проверками, что и по одной: 500 штук дольше обычного ответа ERP
BULK_WAIT_SECONDS = 60.0


@router.get(
    "/erp/catalog/review-scope",
    response_model=ReviewScope,
    operation_id="getCatalogReviewScope",
)
async def get_review_scope(
    authed: Reader,
    q: Search = None,
    partner_id: Annotated[str | None, Query(pattern=r"^[0-9]+$")] = None,
) -> ReviewScope:
    raw = await _erp(authed).data(
        "GET", "catalog/items/review-scope/", params=_params(q=q, partner=partner_id)
    )
    scope = to_review_scope(raw)
    if not allows(authed.access, "erp.stock", "full"):
        # пакетные действия — записи: без полного раздела `erp.stock` BFF их всё равно не пропустит
        scope = scope.model_copy(update={"can_edit": False, "can_publish": False})
    return scope


async def _bulk(authed: Authed, action: str, body: dict[str, Any]) -> Any:
    return await _erp(authed).data(
        "POST", f"catalog/items/{action}/", json=body, wait_seconds=BULK_WAIT_SECONDS
    )


@router.post(
    "/erp/catalog/items/bulk-category",
    response_model=ReviewBulkResult,
    operation_id="bulkCategoryCatalogItems",
)
async def bulk_category_items(body: ReviewBulkCategory, authed: Writer) -> ReviewBulkResult:
    return to_review_bulk(await _bulk(authed, "bulk-category", body.sent()))


@router.post(
    "/erp/catalog/items/bulk-publish",
    response_model=ReviewBulkResult,
    operation_id="bulkPublishCatalogItems",
)
async def bulk_publish_items(body: ItemBulkIds, authed: Writer) -> ReviewBulkResult:
    return to_review_bulk(await _bulk(authed, "bulk-publish", body.sent()))


@router.post(
    "/erp/catalog/items/bulk-return",
    response_model=ReviewBulkResult,
    operation_id="bulkReturnCatalogItems",
)
async def bulk_return_items(body: ReviewBulkReturn, authed: Writer) -> ReviewBulkResult:
    return to_review_bulk(await _bulk(authed, "bulk-return", body.sent()))


@router.post(
    "/erp/catalog/items/bulk-decision-preview",
    response_model=ReviewDecisionPreview,
    operation_id="previewCatalogReviewDecision",
)
async def preview_review_decision(
    body: ReviewDecisionPreviewIn, authed: Writer
) -> ReviewDecisionPreview:
    return to_review_preview(await _bulk(authed, "bulk-decision-preview", body.sent()))


@router.post(
    "/erp/catalog/items/{id}/return",
    response_model=ItemDetail,
    operation_id="returnCatalogItem",
)
async def return_item(id: ItemId, body: ItemReturn, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", f"catalog/items/{id}/return/", json=body.sent())
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.post(
    "/erp/catalog/items/{id}/merge",
    response_model=ItemDetail,
    operation_id="mergeCatalogItem",
)
async def merge_item(id: ItemId, body: ItemMerge, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", f"catalog/items/{id}/merge/", json=body.sent())
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.post(
    "/erp/catalog/proposals/{id}/accept",
    response_model=ItemDetail,
    operation_id="acceptCatalogProposal",
)
async def accept_proposal(id: ItemId, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", f"catalog/field-proposals/{id}/accept/")
    return to_item_detail(raw, show_prices=show_prices(authed))


@router.post(
    "/erp/catalog/proposals/{id}/reject",
    response_model=ItemDetail,
    operation_id="rejectCatalogProposal",
)
async def reject_proposal(id: ItemId, authed: Writer) -> ItemDetail:
    raw = await _erp(authed).data("POST", f"catalog/field-proposals/{id}/reject/")
    return to_item_detail(raw, show_prices=show_prices(authed))


# --- поставщики --------------------------------------------------------------------------------


def _prices_forbidden() -> PlatformError:
    # Цену закупки вводит только тот, кому она открыта: отказ до ERP (ERP отказал бы так же).
    return PlatformError(
        "FORBIDDEN",
        "Цены поставщиков меняет тот, кому они открыты.",
        status_code=403,
        details={"restricted": "supplier_prices"},
    )


@router.get(
    "/erp/catalog/suppliers", response_model=SupplierPage, operation_id="listCatalogSuppliers"
)
async def list_suppliers(
    authed: Reader,
    q: Search = None,
    page: Page = 1,
    page_size: PageSize = 25,
    test: TestScope = None,
) -> SupplierPage:
    data = await _erp(authed).data(
        "GET", "catalog/suppliers/", params=_params(q=q, page=page, page_size=page_size, test=test)
    )
    return to_supplier_page(data, page, page_size)


@router.post(
    "/erp/catalog/suppliers",
    response_model=SupplierDetail,
    status_code=status.HTTP_201_CREATED,
    operation_id="createCatalogSupplier",
)
async def create_supplier(body: SupplierCreate, authed: Writer) -> SupplierDetail:
    raw = await _erp(authed).data("POST", "catalog/suppliers/", json=supplier_to_erp(body.sent()))
    return to_supplier_detail(raw, show_prices=show_prices(authed))


@router.patch(
    "/erp/catalog/suppliers/{id}",
    response_model=SupplierDetail,
    operation_id="updateCatalogSupplier",
)
async def update_supplier(id: ItemId, body: SupplierUpdate, authed: Writer) -> SupplierDetail:
    raw = await _erp(authed).data(
        "PATCH", f"catalog/suppliers/{id}/", json=supplier_to_erp(body.sent())
    )
    return to_supplier_detail(raw, show_prices=show_prices(authed))


@router.post(
    "/erp/catalog/suppliers/{id}/offers",
    response_model=Offer,
    status_code=status.HTTP_201_CREATED,
    operation_id="createSupplierOffer",
)
async def create_offer(id: ItemId, body: OfferCreate, authed: Writer) -> Offer:
    if not show_prices(authed):
        raise _prices_forbidden()
    raw = await _erp(authed).data(
        "POST", f"catalog/suppliers/{id}/offers/", json=offer_create_to_erp(body.sent())
    )
    return to_offer(raw, show_prices=True)


@router.post(
    "/erp/catalog/suppliers/{id}/offers/confirm",
    response_model=OfferConfirmResult,
    operation_id="confirmSupplierOffers",
)
async def confirm_offers(id: ItemId, body: OfferConfirmIn, authed: Writer) -> OfferConfirmResult:
    if not show_prices(authed):
        raise _prices_forbidden()
    payload: dict[str, Any] = {
        "channel": body.channel,
        "from_name": body.from_name,
        "occurred_on": body.occurred_on.isoformat(),
    }
    if body.offer_ids is not None:
        payload["offer_ids"] = [int(x) for x in body.offer_ids]
    raw = await _erp(authed).data("POST", f"catalog/suppliers/{id}/offers/confirm/", json=payload)
    return OfferConfirmResult(confirmed=int(raw["confirmed"]), expired=int(raw["expired"]))


@router.get(
    "/erp/catalog/suppliers/{id}/offers/{offer_id}/history",
    response_model=OfferHistory,
    operation_id="getSupplierOfferHistory",
)
async def offer_history(id: ItemId, offer_id: ItemId, authed: Reader) -> OfferHistory:
    data = await _erp(authed).data("GET", f"catalog/suppliers/{id}/offers/{offer_id}/history/")
    return to_offer_history(data, show_prices=show_prices(authed))


@router.get(
    "/erp/catalog/suppliers/{id}", response_model=SupplierDetail, operation_id="getCatalogSupplier"
)
async def get_supplier(id: ItemId, authed: Reader) -> SupplierDetail:
    raw = await _erp(authed).data("GET", f"catalog/suppliers/{id}/")
    return to_supplier_detail(raw, show_prices=show_prices(authed))


@router.patch(
    "/erp/catalog/suppliers/{id}/offers/{offer_id}",
    response_model=Offer,
    operation_id="updateSupplierOffer",
)
async def update_offer(id: ItemId, offer_id: ItemId, body: OfferUpdate, authed: Writer) -> Offer:
    if body.price is not None and not show_prices(authed):
        raise _prices_forbidden()
    raw = await _erp(authed).data(
        "PATCH", f"catalog/suppliers/{id}/offers/{offer_id}/", json=body.sent()
    )
    return to_offer(raw, show_prices=show_prices(authed))


# --- бригады -----------------------------------------------------------------------------------


@router.get("/erp/catalog/brigades", response_model=BrigadePage, operation_id="listBrigades")
async def list_brigades(
    authed: Reader,
    q: Search = None,
    kind: Annotated[str | None, Query(pattern=r"^(brigade|person|subcontractor)$")] = None,
    include_inactive: bool = False,
    page: Page = 1,
    page_size: PageSize = 25,
) -> BrigadePage:
    data = await _erp(authed).data(
        "GET",
        "catalog/brigades/",
        params=_params(
            q=q,
            kind=kind,
            include_inactive="1" if include_inactive else None,
            page=page,
            page_size=page_size,
        ),
    )
    return to_brigade_page(data, page, page_size, show_rates=show_rates(authed))


@router.post(
    "/erp/catalog/brigades",
    response_model=Brigade,
    status_code=status.HTTP_201_CREATED,
    operation_id="createBrigade",
)
async def create_brigade(body: BrigadeCreate, authed: Writer) -> Brigade:
    raw = await _erp(authed).data("POST", "catalog/brigades/", json=body.sent())
    return to_brigade(raw, show_rates=show_rates(authed))


@router.patch("/erp/catalog/brigades/{id}", response_model=Brigade, operation_id="updateBrigade")
async def update_brigade(id: ItemId, body: BrigadeUpdate, authed: Writer) -> Brigade:
    raw = await _erp(authed).data("PATCH", f"catalog/brigades/{id}/", json=body.sent())
    return to_brigade(raw, show_rates=show_rates(authed))


# --- запросы на новые категории ----------------------------------------------------------------


@router.get(
    "/erp/catalog/category-requests",
    response_model=CategoryRequestList,
    response_model_exclude_unset=True,
    operation_id="listCatalogCategoryRequests",
)
async def list_category_requests(
    authed: Reader, status_filter: Annotated[RequestStatus | None, Query(alias="status")] = None
) -> CategoryRequestList:
    params = {"status": status_filter.upper()} if status_filter else None
    rows = await _erp(authed).pages("catalog/category-requests/", params)
    return CategoryRequestList(items=[to_category_request(r) for r in rows])


@router.post(
    "/erp/catalog/category-requests",
    response_model=CategoryRequest,
    response_model_exclude_unset=True,
    status_code=status.HTTP_201_CREATED,
    operation_id="createCatalogCategoryRequest",
)
async def create_category_request(body: CategoryProposalIn, authed: Writer) -> CategoryRequest:
    raw = await _erp(authed).data("POST", "catalog/category-requests/", json=proposal_to_erp(body))
    return to_category_request(raw)


# --- справочники: курсы, ТН ВЭД, производители ------------------------------------------------


@router.get(
    "/erp/catalog/exchange-rates",
    response_model=ExchangeRatePage,
    operation_id="listCatalogExchangeRates",
)
async def list_rates(
    authed: Reader,
    currency: Annotated[str | None, Query(pattern=r"^[A-Za-z]{3}$")] = None,
    page: Page = 1,
    page_size: PageSize = 25,
) -> ExchangeRatePage:
    data = await _erp(authed).data(
        "GET", "exchange-rates/", params=_params(currency=currency, page=page, page_size=page_size)
    )
    return to_rate_page(data, page, page_size)


@router.get("/erp/catalog/mxik", response_model=MxikPage, operation_id="searchMxik")
async def search_mxik(authed: Reader, q: Search = None) -> MxikPage:
    """План 1.8: подбор МХИК (ИКПУ) из классификатора Налогового комитета. Классификатор не
    ответил — 503 `details.reason = mxik_unavailable`: код вводится вручную."""
    try:
        data = await _erp(authed).data("GET", "master-data/mxik/", params=_params(q=q))
    except PlatformError as exc:
        if exc.status_code == 503:
            raise PlatformError(
                "BACKEND_UNAVAILABLE",
                "Классификатор МХИК не отвечает — введите код вручную.",
                status_code=503,
                source="erp",
                details={"reason": "mxik_unavailable"},
            ) from exc
        raise
    return to_mxik_page(data)


@router.get("/erp/catalog/hs-codes", response_model=HsCodePage, operation_id="listHsCodes")
async def list_hs_codes(
    authed: Reader,
    q: Search = None,
    level: Annotated[int | None, Query()] = None,
    active: bool = False,
    page: Page = 1,
    page_size: PageSize = 25,
) -> HsCodePage:
    data = await _erp(authed).data(
        "GET",
        "master-data/hs-codes/",
        params=_params(
            q=q, level=level, active="1" if active else None, page=page, page_size=page_size
        ),
    )
    return to_hs_page(data, page, page_size)


@router.post(
    "/erp/catalog/hs-codes",
    response_model=HsCode,
    status_code=status.HTTP_201_CREATED,
    operation_id="createHsCode",
)
async def create_hs_code(body: HsCodeCreate, authed: Writer) -> HsCode:
    return to_hs(await _erp(authed).data("POST", "master-data/hs-codes/", json=body.sent()))


@router.patch("/erp/catalog/hs-codes/{id}", response_model=HsCode, operation_id="updateHsCode")
async def update_hs_code(id: ItemId, body: HsCodeUpdate, authed: Writer) -> HsCode:
    return to_hs(await _erp(authed).data("PATCH", f"master-data/hs-codes/{id}/", json=body.sent()))


@router.get(
    "/erp/catalog/manufacturers", response_model=ManufacturerPage, operation_id="listManufacturers"
)
async def list_manufacturers(
    authed: Reader,
    q: Search = None,
    include_inactive: bool = False,
    page: Page = 1,
    page_size: PageSize = 25,
) -> ManufacturerPage:
    data = await _erp(authed).data(
        "GET",
        "catalog/manufacturers/",
        params=_params(
            search=q,
            include_inactive="1" if include_inactive else None,
            page=page,
            page_size=page_size,
        ),
    )
    return to_manufacturer_page(data, page, page_size)


@router.post(
    "/erp/catalog/manufacturers",
    response_model=Manufacturer,
    status_code=status.HTTP_201_CREATED,
    operation_id="createManufacturer",
)
async def create_manufacturer(body: ManufacturerCreate, authed: Writer) -> Manufacturer:
    raw = await _erp(authed).data(
        "POST", "catalog/manufacturers/", json=manufacturer_to_erp(body.sent())
    )
    return to_manufacturer(raw)


@router.patch(
    "/erp/catalog/manufacturers/{id}",
    response_model=Manufacturer,
    operation_id="updateManufacturer",
)
async def update_manufacturer(id: ItemId, body: ManufacturerUpdate, authed: Writer) -> Manufacturer:
    raw = await _erp(authed).data(
        "PATCH", f"catalog/manufacturers/{id}/", json=manufacturer_to_erp(body.sent())
    )
    return to_manufacturer(raw)


__all__ = ["router", "rows_of"]
