"""Расчёт · Склад (контракт: tag `stock`, 0.28.0; D2-2, SPEC-v3 §7.4): остатки и резервы, заказы
поставщикам ЗП, приёмка, отгрузки по проектам; «Запросить цену у поставщика» и резерв строки — в
расчёте (tag `calc`).

BFF не решает (CONVENTIONS.md §2 п. 2): остаток, резерв, переходы статусов заказа, приёмку,
отгрузку и права решает ERP (`/api/v1/stock/*`; коды `supply.manage` и `fulfillment.manage` ERP
выдаёт из раздела `erp.stock`). Здесь — доступ к разделам каталога (чтение — `erp.stock`; действия
— `erp.stock` полный; журнал запросов цены — `erp.calc`), поиск заявки и заказа по бизнес-номеру
(id из номера не разбирается), вырезание цен поставщиков по полям с ограничением и перевод ошибок
ERP.
"""

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, Path, Query, status

from app.api.erp_calc import ErpCalc, Number
from app.clients.erp_company import erp_error
from app.deps import Authed, require
from app.errors import PlatformError, backend_who_can
from app.refusal import who_can_of
from app.row_logos import company_logos
from app.schemas_client_receives import ClientReceives
from app.schemas_eds_projects import DocumentClientLinks, RawDocumentClientLinks
from app.schemas_erp_calc import CalcSheet, to_sheet
from app.schemas_erp_stock import (
    PriceRequest,
    PriceRequestAnswerIn,
    PriceRequestAnswerOnBehalfIn,
    PriceRequestIn,
    PriceRequestList,
    PriceRequestPreview,
    ReceiptLineIn,
    ShipLineIn,
    StockAdjustIn,
    StockBalanceList,
    StockProduct,
    StockReceipts,
    StockReservation,
    StockReservationList,
    StockReserveIn,
    StockShipBlocked,
    StockShipIn,
    StockShipment,
    StockShipmentList,
    StockSupplierList,
    StockTraceList,
    SupplierOrderCancelIn,
    SupplierOrderConfirmIn,
    SupplierOrderCreate,
    SupplierOrderDetail,
    SupplierOrderExpectedDateIn,
    SupplierOrderFromRequest,
    SupplierOrderLineIn,
    SupplierOrderList,
    SupplierOrderPatch,
    SupplierOrderPriceRequestIn,
    SupplierOrderReceiptIn,
    SupplierOrderSendIn,
    SupplierOrderShipIn,
    prices_visible,
    to_balances,
    to_order,
    to_order_list,
    to_price_request,
    to_price_request_preview,
    to_product,
    to_receipts,
    to_reservation,
    to_shipment,
    to_shipments,
    to_suppliers,
    to_trace,
)

router = APIRouter(prefix="/erp", tags=["stock"])

Reader = Annotated[Authed, Depends(require("erp.stock", "read"))]
Actor = Annotated[Authed, Depends(require("erp.stock", "full"))]
CalcReader = Annotated[Authed, Depends(require("erp.calc", "read"))]
LineId = Annotated[str, Path(pattern=r"^[0-9]+$", max_length=12)]
ProductId = Annotated[str, Path(pattern=r"^[0-9]+$", max_length=12)]
ReservationId = Annotated[str, Path(pattern=r"^[0-9]+$", max_length=12)]
RequestId = Annotated[str, Path(pattern=r"^[0-9]+$", max_length=12)]
OrderNumber = Annotated[str, Path(min_length=1, max_length=40)]

# Отказ ERP (409) -> сообщение для человека; подкод — в `details.reason`.
#: Отгружать рано: у отказа есть кто это снимет и проект, где это делают.
_SHIP_BLOCKED = ("CONTRACT_NOT_SIGNED", "INVOICE_NOT_ISSUED")

_CONFLICTS = {
    "NOT_ENOUGH_STOCK": "Столько свободного товара на складе нет.",
    "BELOW_RESERVED": "Остаток не может стать меньше резервов проектов.",
    "BELOW_SHIPPED": "Резерв не может быть меньше уже отгруженного.",
    "TRANSITION_NOT_ALLOWED": "Заказ уже в другом статусе: обновите экран.",
    "ORDER_NOT_DRAFT": "Состав, поставщика и комментарий партнёру можно менять только в черновике.",
    "ORDER_CLOSED": "Заказ закрыт: изменить его нельзя.",
    "ORDER_NOT_CONFIRMED": "Это возможно только по подтверждённому заказу.",
    "ORDER_HAS_RECEIPTS": "По заказу уже есть приёмка: отменить его нельзя.",
    "DELIVERY_REQUIRED": "Письмо не ушло: укажите, как партнёр получил заказ.",
    "SHIPMENT_NOTICE_DUPLICATE": "Эта накладная уже записана.",
    "CANCEL_REASON_REQUIRED": "Укажите причину отмены.",
    "EXPECTED_DATE_REQUIRED": "Укажите ожидаемую дату поставки.",
    "EXPECTED_DATE_BY_ACTION": (
        "Дату отправленного заказа меняют кнопкой «Изменить ожидаемую дату»: там дата и причина."
    ),
    "EXPECTED_DATE_PAST": "Новая дата уже прошла: выберите сегодня или позже.",
    "EXPECTED_DATE_UNCHANGED": "Эта дата уже стоит в заказе: выберите другую.",
    "REASON_REQUIRED": "Укажите причину.",
    "SUPPLIER_EMAIL_REQUIRED": "У поставщика нет почты: укажите адрес для письма.",
    "ORDER_INCOMPLETE": "Не хватает цены или ожидаемой даты.",
    "NOTHING_TO_PRICE": "У всех строк уже есть цена.",
    "EMAIL_FAILED": "Письмо поставщику не ушло. Статус заказа не изменён: повторите позже.",
    "FULFILLMENT_NOT_READY": "Проект ещё не подписан: отгрузка возможна после подписания договора.",
    "CONTRACT_NOT_SIGNED": "Отгрузка ждёт: нужно отметить договор подписанным.",
    "INVOICE_NOT_ISSUED": "Отгрузка ждёт счёта: нужно выставить счёт.",
    "PRODUCT_REQUIRED": "Сначала сопоставьте строку с карточкой каталога.",
    "NO_SHORTAGE": "Дефицита нет: всё удержано резервом или уже заказано.",
    "DEAL_CLOSED": (
        "Заявка закрыта (отказ или проект выполнен): под неё не берётся резерв и не создаётся "
        "заказ партнёру. Товар на склад можно заказать вручную, без заявки."
    ),
    "LINE_NOT_ACTUAL": "Строка принадлежит прежней версии КП.",
    "LINE_NOT_GOODS": "Услугу у поставщика товаров не запрашивают.",
    "RESERVATION_NOT_ACTIVE": "Резерв уже снят или отгружен.",
    "ALREADY_ANSWERED": "Ответ поставщика уже отмечен.",
    "REQUEST_NOT_SENT": "Письмо не ушло: ответ отмечать нечего.",
    "SERVICE_NOT_STOCKED": "Услуги на склад не принимаются.",
    "CALC_NOT_STARTED": "Расчёт ещё не начат.",
    "PARTNER_NAME_REQUIRED": "Укажите, как назвать строки партнёру.",
}
_FIELDS = {"PRICES_FORBIDDEN": "unit_price", "BAD_CURRENCY": "currency"}


def _covering_orders(body: Any) -> list[dict[str, str]]:
    """Живые заказы из отказа ERP (`orders`): только номер и статус."""
    rows = body.get("orders") if isinstance(body, dict) else None
    return [
        {"number": row["number"], "status": row["status"]}
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict)
        and isinstance(row.get("number"), str)
        and isinstance(row.get("status"), str)
    ]


def stock_error(response: Any) -> PlatformError:
    """Ответ ERP -> ошибка контракта: 400 — 422 с полями, 409 — `CONFLICT` с
    `details.reason`, 403 и 404 — с `details.reason` (код ERP в нижнем регистре)."""
    try:
        body = response.json()
    except ValueError:
        body = None
    code = body.get("detail") if isinstance(body, dict) else None
    if not isinstance(code, str):
        return erp_error(response)
    details: dict[str, Any] = {
        "backend_status": response.status_code,
        "backend_code": code,
        "reason": code.lower(),
    }
    for key in ("free", "max", "reserved", "shipped", "missing_prices"):
        value = body.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            details[key] = value
    if isinstance(body.get("missing_date"), bool):
        details["missing_date"] = body["missing_date"]  # ORDER_INCOMPLETE (СЦ-10)
    if response.status_code == 400:
        fields = sorted(body["fields"]) if isinstance(body.get("fields"), dict) else []
        if code in _FIELDS:
            fields = [_FIELDS[code]]
        if fields:
            details["fields"] = fields
        return PlatformError(
            "VALIDATION_FAILED",
            "Проверьте заполнение полей.",
            status_code=422,
            source="erp",
            details=details,
        )
    if response.status_code == 409:
        message = _CONFLICTS.get(code, "Действие сейчас недоступно: обновите экран.")
        covering = _covering_orders(body)
        project = body.get("project") if isinstance(body, dict) else None
        if code not in _SHIP_BLOCKED or not isinstance(project, str):
            project = None
        if covering:
            details["orders"] = covering  # NO_SHORTAGE: где товар этой заявки
        return PlatformError(
            "CONFLICT",
            message,
            status_code=409,
            source="erp",
            details=details,
            next={"action": "open", "target": f"/erp/stock/{quote(covering[0]['number'])}"}
            if covering
            else {"action": "open", "target": f"/eds/projects/{quote(project)}"}
            if project
            else None,
            who_can=backend_who_can("erp", response),
        )
    if response.status_code in (403, 404):
        error = erp_error(response)
        error.body.details = {**(error.body.details or {}), "reason": code.lower()}
        if code in _FIELDS:
            error.body.details["fields"] = [_FIELDS[code]]
        return error
    return erp_error(response)


class ErpStock(ErpCalc):
    """Вызовы `/api/v1/stock/*` от имени сотрудника; заявка и заказ ищутся по бизнес-номеру."""

    async def stock(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        preparatory: bool = False,
    ) -> Any:
        response = await self._call(
            "erp",
            method,
            f"/api/v1/stock/{path}",
            json=json,
            params=params,
            preparatory=preparatory,
        )
        if response.status_code >= 400:
            raise stock_error(response)
        return response.json()

    async def order_id(self, number: str) -> int:
        """Заказ поставщику по номеру ЗП: точный отбор `?number=`; `id` из номера не разбирается."""
        data = await self.stock("GET", "orders/", params={"number": number})
        for row in data.get("results", []) if isinstance(data, dict) else []:
            if isinstance(row, dict) and row.get("number") == number:
                return int(row["id"])
        raise PlatformError(
            "NOT_FOUND",
            "Заказа с таким номером нет.",
            status_code=404,
            source="erp",
            details={"reason": "order_not_found"},
        )


def _erp(authed: Authed) -> ErpStock:
    return ErpStock(authed.call)


def _prices(authed: Authed) -> bool:
    return prices_visible(authed.fields, authed.access)


async def _order_lines(erp: ErpStock, lines: list[SupplierOrderLineIn]) -> list[dict[str, Any]]:
    """Строки заказа для ERP: номер заявки -> id сделки (один поиск на номер), `line_id` — строка
    расчёта этой заявки. `request` и `line_id` — только вместе; оба `null` отвязывают строку от
    проекта, без обоих ключей привязка не меняется."""
    deals: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    for line in lines:
        row = line.model_dump(exclude_unset=True)
        row["product_id"] = int(row["product_id"])
        if "id" in row:
            row["id"] = int(row["id"])
        request = row.pop("request", None)
        line_id = row.pop("line_id", None)
        if "request" in line.model_fields_set or "line_id" in line.model_fields_set:
            if (request is None) != (line_id is None):
                raise PlatformError(
                    "VALIDATION_FAILED",
                    "Проверьте заполнение полей.",
                    status_code=422,
                    details={
                        "fields": ["line_id" if request is not None else "request"],
                        "reason": "request_and_line_together",
                    },
                )
            if request is None:
                row["deal_id"] = None
                row["quote_item_id"] = None
            else:
                if request not in deals:
                    deals[request] = await erp.deal_id(request)
                row["deal_id"] = deals[request]
                row["quote_item_id"] = int(line_id)
        rows.append(row)
    return rows


# --- остатки и резервы -------------------------------------------------------------------------


@router.get("/stock/balances", response_model=StockBalanceList, operation_id="listStockBalances")
async def list_balances(
    authed: Reader,
    q: Annotated[str | None, Query(max_length=200)] = None,
    only: Annotated[str | None, Query(pattern=r"^(reserved|incoming)$")] = None,
) -> StockBalanceList:
    params = {k: v for k, v in (("q", q), ("only", only)) if v}
    return to_balances(await _erp(authed).stock("GET", "balances/", params=params or None))


@router.get(
    "/stock/balances/{product_id}", response_model=StockProduct, operation_id="getStockProduct"
)
async def get_product(authed: Reader, product_id: ProductId) -> StockProduct:
    return to_product(await _erp(authed).stock("GET", f"balances/{int(product_id)}/"))


@router.post("/stock/adjustments", response_model=StockProduct, operation_id="adjustStock")
async def adjust(authed: Actor, body: StockAdjustIn) -> StockProduct:
    payload = body.model_dump(exclude_none=True)
    payload["product_id"] = int(payload["product_id"])
    return to_product(await _erp(authed).stock("POST", "adjustments/", json=payload))


@router.get(
    "/stock/reservations",
    response_model=StockReservationList,
    operation_id="listStockReservations",
)
async def list_reservations(
    authed: Reader,
    request: Annotated[str | None, Query(max_length=40)] = None,
    product_id: Annotated[str | None, Query(pattern=r"^[0-9]+$", max_length=12)] = None,
) -> StockReservationList:
    erp = _erp(authed)
    params: dict[str, Any] = {}
    if request:
        params["deal_id"] = await erp.deal_id(request)
    if product_id:
        params["product_id"] = int(product_id)
    data = await erp.stock("GET", "reservations/", params=params or None)
    receives = data.get("client_receives")
    blocked = data.get("ship_blocked")
    return StockReservationList(
        items=[to_reservation(r) for r in data.get("results", [])],
        client_receives=ClientReceives.model_validate(receives) if receives else None,
        ship_blocked=StockShipBlocked(
            reason=blocked["reason"],
            who_can=who_can_of(blocked["who_can"]) or [],
            project=blocked["project"],
        )
        if blocked
        else None,
    )


@router.delete(
    "/stock/reservations/{reservation_id}",
    response_model=StockReservation,
    operation_id="releaseStockReservation",
)
async def release_reservation(authed: Actor, reservation_id: ReservationId) -> StockReservation:
    return to_reservation(
        await _erp(authed).stock("DELETE", f"reservations/{int(reservation_id)}/")
    )


# --- резерв строки и запрос цены в расчёте -----------------------------------------------------


async def _sheet(erp: ErpStock, authed: Authed, deal_id: int) -> CalcSheet:
    raw = await erp.call_calc("GET", f"{deal_id}/")
    return to_sheet(raw, authed.fields, authed.access)


@router.put(
    "/calc/{number}/lines/{line_id}/reserve",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="reserveCalcLine",
    tags=["calc"],
)
async def reserve_line(
    authed: Actor, number: Number, line_id: LineId, body: StockReserveIn
) -> CalcSheet:
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    await erp.stock(
        "POST",
        "reservations/",
        json={"deal_id": deal_id, "quote_item_id": int(line_id), "quantity": body.quantity},
    )
    return await _sheet(erp, authed, deal_id)


@router.delete(
    "/calc/{number}/lines/{line_id}/reserve",
    response_model=CalcSheet,
    response_model_exclude_unset=True,
    operation_id="releaseCalcLineReservation",
    tags=["calc"],
)
async def release_line(authed: Actor, number: Number, line_id: LineId) -> CalcSheet:
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    held = await erp.stock("GET", "reservations/", params={"deal_id": deal_id})
    found = next(
        (r for r in held.get("results", []) if str(r.get("quote_item_id")) == line_id), None
    )
    if found is None:
        raise PlatformError(
            "NOT_FOUND",
            "Резерва у этой строки нет.",
            status_code=404,
            source="erp",
            details={"reason": "reservation_not_found"},
        )
    await erp.stock("DELETE", f"reservations/{int(found['id'])}/")
    return await _sheet(erp, authed, deal_id)


@router.get(
    "/calc/{number}/price-requests",
    response_model=PriceRequestList,
    operation_id="listCalcPriceRequests",
    tags=["calc"],
)
async def list_price_requests(authed: CalcReader, number: Number) -> PriceRequestList:
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    data = await erp.stock("GET", "price-requests/", params={"deal_id": deal_id})
    show = prices_visible(authed.fields, authed.access)
    return PriceRequestList(
        items=[to_price_request(r, show_prices=show) for r in data.get("results", [])]
    )


def _price_request_payload(deal_id: Any, body: PriceRequestIn) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "deal_id": deal_id,
        "supplier_id": int(body.supplier_id),
        "line_ids": [int(i) for i in body.line_ids],
    }
    if body.note:
        payload["note"] = body.note
    if body.to_email:
        payload["to_email"] = str(body.to_email)
    if body.partner_names:
        payload["partner_names"] = [
            {"line_id": int(row.line_id), "name": row.name, "article": row.article or ""}
            for row in body.partner_names
        ]
    return payload


@router.post(
    "/calc/{number}/price-requests/preview",
    response_model=PriceRequestPreview,
    operation_id="previewCalcPriceRequest",
    tags=["calc"],
)
async def preview_price_request(
    authed: Actor, number: Number, body: PriceRequestIn
) -> PriceRequestPreview:
    """Что увидит партнёр: тема, строки нашими словами, заметка, адрес. Ничего не отправляет."""
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    return to_price_request_preview(
        await erp.stock(
            "POST",
            "price-requests/preview/",
            json=_price_request_payload(deal_id, body),
            preparatory=True,
        )
    )


@router.post(
    "/calc/{number}/price-requests",
    response_model=PriceRequest,
    operation_id="createCalcPriceRequest",
    tags=["calc"],
)
async def create_price_request(authed: Actor, number: Number, body: PriceRequestIn) -> PriceRequest:
    erp = _erp(authed)
    deal_id = await erp.deal_id(number)
    return to_price_request(
        await erp.stock("POST", "price-requests/", json=_price_request_payload(deal_id, body))
    )


@router.post(
    "/price-requests/{request_id}/answer",
    response_model=PriceRequest,
    operation_id="answerPriceRequest",
    tags=["calc"],
)
async def answer_price_request(
    authed: Actor,
    request_id: RequestId,
    body: Annotated[PriceRequestAnswerIn | None, Body()] = None,
) -> PriceRequest:
    note = body.note if body is not None and body.note else ""
    return to_price_request(
        await _erp(authed).stock(
            "POST", f"price-requests/{int(request_id)}/answer/", json={"note": note}
        )
    )


def _answer_payload(body: PriceRequestAnswerOnBehalfIn) -> dict[str, Any]:
    lines = []
    for row in body.lines:
        item: dict[str, Any] = {"id": int(row.id), "no_offer": row.no_offer}
        if row.unit_price is not None:
            item["unit_price"] = row.unit_price
        if row.lead_days is not None:
            item["lead_days"] = row.lead_days
        if row.availability:
            item["availability"] = row.availability
        if row.analogue:
            item["analogue"] = row.analogue
        lines.append(item)
    payload: dict[str, Any] = {
        "lines": lines,
        "channel": body.channel,
        "from_name": body.from_name,
        "occurred_on": body.occurred_on.isoformat(),
    }
    if body.note:
        payload["note"] = body.note
    if body.currency:
        payload["currency"] = body.currency
    if body.valid_until:
        payload["valid_until"] = body.valid_until.isoformat()
    return payload


@router.post(
    "/price-requests/{request_id}/answer-on-behalf",
    response_model=PriceRequest,
    operation_id="answerPriceRequestOnBehalf",
    tags=["calc"],
)
async def answer_price_request_on_behalf(
    authed: Actor, request_id: RequestId, body: PriceRequestAnswerOnBehalfIn
) -> PriceRequest:
    return to_price_request(
        await _erp(authed).stock(
            "POST",
            f"price-requests/{int(request_id)}/answer-on-behalf/",
            json=_answer_payload(body),
        ),
        show_prices=prices_visible(authed.fields, authed.access),
    )


# --- поставщики и заказы -----------------------------------------------------------------------


@router.get("/stock/suppliers", response_model=StockSupplierList, operation_id="listStockSuppliers")
async def list_suppliers(
    authed: Reader, q: Annotated[str | None, Query(max_length=100)] = None
) -> StockSupplierList:
    return to_suppliers(
        await _erp(authed).stock("GET", "suppliers/", params={"q": q} if q else None)
    )


@router.get("/stock/orders", response_model=SupplierOrderList, operation_id="listSupplierOrders")
async def list_orders(
    authed: Reader,
    status_: Annotated[
        str | None, Query(alias="status", pattern=r"^(draft|sent|confirmed|received|cancelled)$")
    ] = None,
    supplier_id: Annotated[str | None, Query(pattern=r"^[0-9]+$", max_length=12)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    overdue: Annotated[bool, Query()] = False,
) -> SupplierOrderList:
    params: dict[str, Any] = {}
    if status_:
        params["status"] = status_
    if supplier_id:
        params["supplier_id"] = int(supplier_id)
    if q:
        params["q"] = q
    if overdue:
        params["overdue"] = 1
    data = await _erp(authed).stock("GET", "orders/", params=params or None)
    orders = to_order_list(data, _prices(authed))
    logos = await company_logos(authed, [int(o.supplier.id) for o in orders.items if o.supplier])
    for order in orders.items:
        if order.supplier:
            order.supplier.logo_url = logos.get(int(order.supplier.id))
    return orders


@router.get(
    "/stock/overdue", response_model=SupplierOrderList, operation_id="listOverdueSupplierOrders"
)
async def list_overdue(authed: Actor) -> SupplierOrderList:
    data = await _erp(authed).stock("GET", "orders/", params={"overdue": 1})
    return to_order_list(data, _prices(authed))


@router.post(
    "/stock/orders",
    response_model=SupplierOrderDetail,
    status_code=status.HTTP_201_CREATED,
    operation_id="createSupplierOrder",
)
async def create_order(authed: Actor, body: SupplierOrderCreate) -> SupplierOrderDetail:
    erp = _erp(authed)
    payload: dict[str, Any] = {
        "supplier_id": int(body.supplier_id),
        "lines": await _order_lines(erp, body.lines),
    }
    if body.expected_date is not None:
        payload["expected_date"] = body.expected_date.isoformat()
    if body.note is not None:
        payload["note"] = body.note
    if body.partner_note is not None:
        payload["partner_note"] = body.partner_note
    if body.currency:
        payload["currency"] = body.currency
    return to_order(await erp.stock("POST", "orders/", json=payload), _prices(authed))


@router.post(
    "/stock/orders/from-request",
    response_model=SupplierOrderDetail,
    status_code=status.HTTP_201_CREATED,
    operation_id="createSupplierOrderFromRequest",
)
async def create_order_from_request(
    authed: Actor, body: SupplierOrderFromRequest
) -> SupplierOrderDetail:
    erp = _erp(authed)
    deal_id = await erp.deal_id(body.request)
    data = await erp.stock(
        "POST", "orders/from-deal/", json={"deal_id": deal_id, "supplier_id": int(body.supplier_id)}
    )
    return to_order(data, _prices(authed))


@router.get(
    "/stock/orders/{order_number}",
    response_model=SupplierOrderDetail,
    operation_id="getSupplierOrder",
)
async def get_order(authed: Reader, order_number: OrderNumber) -> SupplierOrderDetail:
    erp = _erp(authed)
    order_id = await erp.order_id(order_number)
    return to_order(await erp.stock("GET", f"orders/{order_id}/"), _prices(authed))


@router.patch(
    "/stock/orders/{order_number}",
    response_model=SupplierOrderDetail,
    operation_id="updateSupplierOrder",
)
async def update_order(
    authed: Actor, order_number: OrderNumber, body: SupplierOrderPatch
) -> SupplierOrderDetail:
    patch = body.model_dump(exclude_unset=True, exclude={"lines", "expected_date"})
    erp = _erp(authed)
    if "supplier_id" in patch:
        patch["supplier_id"] = int(patch["supplier_id"])
    if "expected_date" in body.model_fields_set:
        patch["expected_date"] = body.expected_date.isoformat() if body.expected_date else None
    if not patch and body.lines is None:
        raise PlatformError(
            "VALIDATION_FAILED",
            "Проверьте заполнение полей.",
            status_code=422,
            details={"reason": "nothing_to_change"},
        )
    if body.lines is not None:
        patch["lines"] = await _order_lines(erp, body.lines)
    order_id = await erp.order_id(order_number)
    return to_order(await erp.stock("PATCH", f"orders/{order_id}/", json=patch), _prices(authed))


async def _transition(
    authed: Authed, order_number: str, action: str, payload: dict[str, Any]
) -> SupplierOrderDetail:
    erp = _erp(authed)
    order_id = await erp.order_id(order_number)
    data = await erp.stock("POST", f"orders/{order_id}/{action}/", json=payload)
    return to_order(data, _prices(authed))


@router.post(
    "/stock/orders/{order_number}/send",
    response_model=SupplierOrderDetail,
    operation_id="sendSupplierOrder",
)
async def send_order(
    authed: Actor,
    order_number: OrderNumber,
    body: Annotated[SupplierOrderSendIn | None, Body()] = None,
) -> SupplierOrderDetail:
    email = str(body.to_email) if body is not None and body.to_email else ""
    payload: dict[str, Any] = {"to_email": email}
    if body is not None and body.partner_names:
        payload["partner_names"] = [
            {"line_id": int(row.line_id), "name": row.name, "article": row.article or ""}
            for row in body.partner_names
        ]
    return await _transition(authed, order_number, "send", payload)


@router.get(
    "/stock/orders/{order_number}/price-requests",
    response_model=PriceRequestList,
    operation_id="listOrderPriceRequests",
)
async def list_order_price_requests(authed: Reader, order_number: OrderNumber) -> PriceRequestList:
    """Запросы цены из этого заказа — в том числе без сделки, которых нет в журнале расчёта."""
    erp = _erp(authed)
    order_id = await erp.order_id(order_number)
    data = await erp.stock("GET", "price-requests/", params={"supplier_order_id": order_id})
    show = _prices(authed)
    return PriceRequestList(
        items=[to_price_request(r, show_prices=show) for r in data.get("results", [])]
    )


@router.post(
    "/stock/orders/{order_number}/price-request",
    response_model=PriceRequest,
    operation_id="requestSupplierOrderPrice",
)
async def request_order_price(
    authed: Actor,
    order_number: OrderNumber,
    body: Annotated[SupplierOrderPriceRequestIn | None, Body()] = None,
) -> PriceRequest:
    """«Запросить цену» из черновика заказа (СЦ-10): строки без цены — партнёру этого заказа."""
    erp = _erp(authed)
    order_id = await erp.order_id(order_number)
    payload: dict[str, Any] = {}
    if body is not None and body.line_ids:
        payload["line_ids"] = [int(i) for i in body.line_ids]
    if body is not None and body.note:
        payload["note"] = body.note
    if body is not None and body.to_email:
        payload["to_email"] = str(body.to_email)
    return to_price_request(
        await erp.stock("POST", f"orders/{order_id}/price-request/", json=payload)
    )


@router.post(
    "/stock/orders/{order_number}/confirm",
    response_model=SupplierOrderDetail,
    operation_id="confirmSupplierOrder",
)
async def confirm_order(
    authed: Actor,
    order_number: OrderNumber,
    body: Annotated[SupplierOrderConfirmIn | None, Body()] = None,
) -> SupplierOrderDetail:
    payload: dict[str, Any] = {}
    if body is not None and body.expected_date is not None:
        payload["expected_date"] = body.expected_date.isoformat()
    if body is not None and body.delivery:
        payload["delivery"] = body.delivery
        payload["delivery_note"] = body.delivery_note or ""
    if body is not None and body.source:
        payload["source"] = body.source
        payload["person"] = body.person or ""
        if body.occurred_on is not None:
            payload["occurred_on"] = body.occurred_on.isoformat()
        if body.comment:
            payload["comment"] = body.comment
    return await _transition(authed, order_number, "confirm", payload)


@router.post(
    "/stock/orders/{order_number}/expected-date",
    response_model=SupplierOrderDetail,
    operation_id="changeSupplierOrderExpectedDate",
)
async def change_expected_date(
    authed: Actor, order_number: OrderNumber, body: SupplierOrderExpectedDateIn
) -> SupplierOrderDetail:
    """Новая ожидаемая дата отправленного или подтверждённого заказа (ORDER-DATE-1)."""
    return await _transition(authed, order_number, "expected-date", body.model_dump(mode="json"))


@router.post(
    "/stock/orders/{order_number}/ship",
    response_model=SupplierOrderDetail,
    operation_id="shipSupplierOrder",
)
async def ship_order(
    authed: Actor, order_number: OrderNumber, body: SupplierOrderShipIn
) -> SupplierOrderDetail:
    """«Партнёр отгрузил»: сотрудник записывает отгрузку за партнёра (ПАРТНЁР-ЗА-2)."""
    return await _transition(
        authed, order_number, "ship", body.model_dump(mode="json", exclude_none=True)
    )


@router.post(
    "/stock/orders/{order_number}/cancel",
    response_model=SupplierOrderDetail,
    operation_id="cancelSupplierOrder",
)
async def cancel_order(
    authed: Actor,
    order_number: OrderNumber,
    body: SupplierOrderCancelIn,
) -> SupplierOrderDetail:
    return await _transition(
        authed,
        order_number,
        "cancel",
        {"reason": body.reason},
    )


@router.post(
    "/stock/orders/{order_number}/receipts",
    response_model=SupplierOrderDetail,
    operation_id="receiveSupplierOrder",
)
async def receive_order(
    authed: Actor, order_number: OrderNumber, body: SupplierOrderReceiptIn
) -> SupplierOrderDetail:
    payload: dict[str, Any] = {
        "lines": [_receipt_line(line) for line in body.lines],
    }
    if body.supplier_doc:
        payload["supplier_doc"] = body.supplier_doc
    if body.note:
        payload["note"] = body.note
    return await _transition(authed, order_number, "receipts", payload)


# --- приёмка и отгрузки ------------------------------------------------------------------------


@router.get("/stock/receipts", response_model=StockReceipts, operation_id="listStockReceipts")
async def list_receipts(authed: Reader) -> StockReceipts:
    return to_receipts(await _erp(authed).stock("GET", "receipts/"))


@router.get("/stock/shipments", response_model=StockShipmentList, operation_id="listStockShipments")
async def list_shipments(
    authed: Reader, request: Annotated[str | None, Query(max_length=40)] = None
) -> StockShipmentList:
    erp = _erp(authed)
    params = {"deal_id": await erp.deal_id(request)} if request else None
    return to_shipments(await erp.stock("GET", "shipments/", params=params))


@router.post(
    "/stock/shipments",
    response_model=StockShipment,
    status_code=status.HTTP_201_CREATED,
    operation_id="shipFromStock",
)
async def ship(authed: Actor, body: StockShipIn) -> StockShipment:
    erp = _erp(authed)
    payload: dict[str, Any] = {
        "deal_id": await erp.deal_id(body.request),
        "lines": [_ship_line(line) for line in body.lines],
    }
    for key in ("tracking", "carrier", "note"):
        value = getattr(body, key)
        if value:
            payload[key] = value
    return to_shipment(await erp.stock("POST", "shipments/", json=payload))


def _receipt_line(line: ReceiptLineIn) -> dict[str, Any]:
    """Строка приёмки для ERP: серийные, партия, документ — как ввели; обязательность решает ERP."""
    out: dict[str, Any] = {
        "order_line_id": int(line.order_line_id),
        "quantity": line.quantity,
        "cell": line.cell or "",
    }
    if line.serials:
        out["serials"] = line.serials
    if line.lot:
        out["lot"] = line.lot
    for key in ("expiry_date", "doc_valid_until"):
        value = getattr(line, key)
        if value is not None:
            out[key] = value.isoformat()
    if line.doc_number:
        out["doc_number"] = line.doc_number
    return out


def _ship_line(line: ShipLineIn) -> dict[str, Any]:
    out: dict[str, Any] = {"reservation_id": int(line.reservation_id), "quantity": line.quantity}
    if line.units:
        out["units"] = [{"unit_id": int(u.unit_id), "quantity": u.quantity} for u in line.units]
    return out


@router.get("/stock/trace", response_model=StockTraceList, operation_id="searchStockTrace")
async def search_trace(
    authed: Reader, q: Annotated[str, Query(min_length=1, max_length=100)]
) -> StockTraceList:
    """Прослеживаемость (ADR-0021): поиск по серийному или партии — откуда и куда; решает ERP."""
    return to_trace(await _erp(authed).stock("GET", "trace/", params={"q": q.strip()}))


# --- ссылки партнёра на запрос цены и заказ в Кабинете (ДК-5) -------------------------------


async def _partner_links(
    erp: ErpStock, method: str, path: str, *, empty_on_forbidden: bool
) -> DocumentClientLinks:
    """Список ссылок или отзыв: ERP решает право (`supply.manage`) и отбирает ссылки документа.
    Нет права на чтение — пустой список (блок на экране скрыт); на отзыв — 403 как есть."""
    response = await erp._call("erp", method, f"/api/v1/stock/{path}")
    if response.status_code == status.HTTP_403_FORBIDDEN and empty_on_forbidden:
        return DocumentClientLinks(links=[], can_revoke=False, new_link_possible=False)
    if response.status_code >= 400:
        raise stock_error(response)
    raw = RawDocumentClientLinks.model_validate(response.json())
    return DocumentClientLinks(
        links=raw.links, can_revoke=raw.can_revoke, new_link_possible=raw.new_link_possible
    )


@router.get(
    "/stock/orders/{order_number}/partner-links",
    response_model=DocumentClientLinks,
    operation_id="getSupplierOrderPartnerLinks",
)
async def order_partner_links(authed: Reader, order_number: OrderNumber) -> DocumentClientLinks:
    """Кому из контактов партнёра ушла ссылка на заказ и открывали ли её (адрес замаскирован)."""
    erp = _erp(authed)
    order_id = await erp.order_id(order_number)
    return await _partner_links(
        erp, "GET", f"orders/{order_id}/partner-links/", empty_on_forbidden=True
    )


@router.post(
    "/stock/orders/{order_number}/partner-links/revoke",
    response_model=DocumentClientLinks,
    operation_id="revokeSupplierOrderPartnerLinks",
)
async def revoke_order_partner_links(
    authed: Actor, order_number: OrderNumber
) -> DocumentClientLinks:
    """«Отозвать ссылку»: ERP гасит ссылки ЭТОГО заказа у всех контактов и пишет журнал заказа."""
    erp = _erp(authed)
    order_id = await erp.order_id(order_number)
    return await _partner_links(
        erp, "POST", f"orders/{order_id}/revoke-partner-links/", empty_on_forbidden=False
    )


@router.get(
    "/price-requests/{request_id}/partner-links",
    response_model=DocumentClientLinks,
    operation_id="getPriceRequestPartnerLinks",
    tags=["calc"],
)
async def price_request_partner_links(
    authed: CalcReader, request_id: RequestId
) -> DocumentClientLinks:
    """Кому из контактов партнёра ушла ссылка на запрос цены и открывали ли её."""
    return await _partner_links(
        _erp(authed),
        "GET",
        f"price-requests/{int(request_id)}/partner-links/",
        empty_on_forbidden=True,
    )


@router.post(
    "/price-requests/{request_id}/partner-links/revoke",
    response_model=DocumentClientLinks,
    operation_id="revokePriceRequestPartnerLinks",
    tags=["calc"],
)
async def revoke_price_request_partner_links(
    authed: Actor, request_id: RequestId
) -> DocumentClientLinks:
    """«Отозвать ссылку» запроса цены: ссылки только этого запроса."""
    return await _partner_links(
        _erp(authed),
        "POST",
        f"price-requests/{int(request_id)}/revoke-partner-links/",
        empty_on_forbidden=False,
    )
