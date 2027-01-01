"""Склад и закупки: схемы `Stock*`, `SupplierOrder*`, `PriceRequest*` из
packages/contracts/openapi/platform-bff.yaml (D2-2) и перевод ответов ERP (`/api/v1/stock/*`,
`inventory.services`, `supply.services`) в ответ Платформы.

BFF не решает: остаток, резерв, переходы статусов заказа, приёмку, отгрузку и права решает ERP
(`supply.manage`, `fulfillment.manage`). Здесь — номера заявок и заказов вместо внутренних id, пути
SPA, вырезание цен поставщиков по полям с ограничением (`platform-rbac.yaml` `restricted_fields`):
цену в заказе и сумму заказа видит группа `supplier_prices`, `cost_margin` или держатель зоны
товаров (`erp.calc.goods`) — те же правила, что в расчёте D2-1.
"""

import datetime as dt
import re
from collections.abc import Collection, Mapping
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_serializer,
    model_validator,
)

from app.feeds.models import PersonRef
from app.feeds.numbers import deal_kind, deal_step
from app.feeds.text import segment
from app.refusal import RefusalPerson, who_can_of
from app.schemas_client_receives import ClientReceives
from app.schemas_erp_calc import zones_of
from app.schemas_item_ref import ItemRef, item_ref
from app.schemas_person import person_of

DIGITS = r"^[0-9]+$"
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
DECIMAL = r"^-?[0-9]+(\.[0-9]+)?$"
OrderStatus = Literal["draft", "sent", "confirmed", "received", "cancelled"]
ReservationStatus = Literal["active", "released", "fulfilled"]
# ADR-0021 (L0-3): учёт единиц категории и вид единицы прослеживаемости.
TrackingClass = Literal["serial", "lot", "none"]
TraceKind = Literal["serial", "lot"]
Serial = Annotated[str, Field(max_length=100)]

# --- ответ BFF ---------------------------------------------------------------------------------


class StockRights(BaseModel):
    manage: bool
    ship: bool


class StockOrderRights(BaseModel):
    manage: bool
    ship: bool
    prices: bool


class StockRequestRef(BaseModel):
    number: str
    client: str | None
    path: str


class StockCell(BaseModel):
    cell: str | None
    on_hand: float


class StockRow(BaseModel):
    product_id: str
    item: ItemRef
    name: str
    article: str
    unit: str
    on_hand: float
    reserved: float
    free: float
    incoming: float
    next_expected: dt.date | None
    cells: list[StockCell]


class StockBalanceList(BaseModel):
    items: list[StockRow]
    rights: StockRights


class StockTraceUnitRef(BaseModel):
    id: str
    kind: TraceKind
    number: str
    expiry_date: dt.date | None
    available: float


class StockReservation(BaseModel):
    id: str
    product_id: str
    product_name: str
    #: ЕД-4: позиция с миниатюрой и нашим артикулом; `None` — старая ERP без `item`
    item: ItemRef | None = None
    request: StockRequestRef
    line_id: str | None
    quantity: float
    shipped_quantity: float
    remaining: int
    status: ReservationStatus
    created_at: dt.datetime
    created_by: PersonRef | None
    tracking: TrackingClass
    units: list[StockTraceUnitRef]


class StockShipBlocked(BaseModel):
    """Отгружать рано: договор не подписан или счёт не выставлен; кто это делает и проект."""

    reason: Literal["contract", "invoice"]
    who_can: list[RefusalPerson]
    project: str | None = None

    @field_serializer("who_can")
    def _present(self, people: list[RefusalPerson]) -> list[dict[str, Any]]:
        return [person.model_dump(exclude_none=True) for person in people]


class StockReservationList(BaseModel):
    items: list[StockReservation]
    #: По заявке: что получит клиент, когда отгрузкой уйдёт весь товар (решение ERP, OUT-C2).
    client_receives: ClientReceives | None = None
    #: По заявке: отгружать рано — почему и кто это снимет.
    ship_blocked: StockShipBlocked | None = None


class StockIncomingOrder(BaseModel):
    number: str
    status: OrderStatus
    supplier: str
    expected_date: dt.date | None
    quantity_left: float
    path: str


class StockMovement(BaseModel):
    kind: Literal["receipt", "shipment", "adjustment"]
    quantity: float
    cell: str | None
    at: dt.datetime
    by: PersonRef | None
    note: str | None


class StockProduct(StockRow):
    reservations: list[StockReservation]
    incoming_orders: list[StockIncomingOrder]
    movements: list[StockMovement]
    rights: StockRights


class StockSupplierRef(BaseModel):
    id: str
    name: str
    email: str | None = None
    # ЕД-3: логотип поставщика в списке заказов (пакетно); `None` — буквы названия
    logo_url: str | None = None


class StockSupplierItem(BaseModel):
    id: str
    name: str
    inn: str | None
    email: str | None


class StockSupplierList(BaseModel):
    items: list[StockSupplierItem]


class SupplierOrderActions(BaseModel):
    edit: bool
    send: bool
    request_price: bool = False
    # Б-5: заказ отправлен, письмо партнёру не ушло — «Отправить повторно» (тот же POST send)
    resend: bool = False
    confirm: bool
    # ПАРТНЁР-ЗА-2: подтверждённый заказ — «Партнёр отгрузил»
    ship: bool = False
    receive: bool
    # ORDER-DATE-1: отправленный или подтверждённый заказ — «Изменить ожидаемую дату»
    reschedule: bool = False
    cancel: bool


class SupplierOrderRow(BaseModel):
    number: str
    status: OrderStatus
    mail_state: Literal["queued", "sent", "failed"] | None = Field(
        default=None,
        description=(
            "СНАБ-1: итог письма у отправленного заказа — в очереди, ушло или не ушло; "
            "у остальных статусов null. «Отправлен поставщику» показывают при sent "
            "(или null: уведомление в Кабинете без письма)."
        ),
    )
    supplier: StockSupplierRef | None = Field(
        description=(
            "Черновик «Поставщик не выбран» (строки принятого КП без предложения партнёра): null; "
            "отправить его нельзя, пока поставщик не выбран"
        )
    )
    expected_date: dt.date | None
    overdue: bool
    days_overdue: int | None
    currency: str | None
    lines_count: int
    quantity: float
    received_quantity: float
    receipt_state: Literal["none", "partial", "full"]
    total: str | None
    requests: list[StockRequestRef]
    created_at: dt.datetime
    created_by: PersonRef | None
    actions: SupplierOrderActions
    path: str


class SupplierOrderList(BaseModel):
    items: list[SupplierOrderRow]
    rights: StockOrderRights


class SupplierOrderLineOffer(BaseModel):
    incoterms: str | None
    valid_until: dt.date | None
    expired: bool


class SupplierOrderLine(BaseModel):
    id: str
    position: int
    product_id: str | None
    item: ItemRef | None = None
    name: str
    article: str
    unit: str
    quantity: float
    received_quantity: float
    unit_price: str | None
    line_total: str | None
    request: StockRequestRef | None
    line_id: str | None
    offer: SupplierOrderLineOffer | None
    price_from_calc: bool = Field(
        description="Цена строки — закупка из расчёта проекта, а не цена партнёра из каталога"
    )
    tracking: TrackingClass
    requires_doc: bool
    needs_partner_name: bool = Field(
        description=(
            "Название строки — слова клиента: чтобы отправить заказ, его назвать для партнёра "
            "(`name` — подсказка)"
        ),
    )


class StockDoneReceiptLine(BaseModel):
    name: str
    item: ItemRef | None = None
    quantity: float
    unit: str = ""
    cell: str | None
    units: list[str]
    expiry_date: dt.date | None
    doc_number: str | None
    doc_valid_until: dt.date | None


class SupplierOrderReceiptLine(StockDoneReceiptLine):
    order_line_id: str


class SupplierOrderReceipt(BaseModel):
    id: str
    received_at: dt.datetime
    received_by: PersonRef | None
    supplier_doc: str | None
    note: str | None
    lines: list[SupplierOrderReceiptLine]


class SupplierOrderLogEntry(BaseModel):
    kind: Literal[
        "created", "edited", "sent", "confirmed", "receipt", "received", "cancelled", "overdue"
    ]
    at: dt.datetime
    by: PersonRef | None
    detail: str | None


class SupplierOrderMail(BaseModel):
    """Итог письма партнёру (0.10, FR-12): в очереди, отправлено или не отправлено с причиной."""

    model_config = ConfigDict(extra="forbid")
    state: Literal["queued", "sent", "failed"]
    reason: str | None


class SupplierOrderPriceRequestState(BaseModel):
    id: str
    requested_at: dt.datetime
    status: Literal["sent", "failed"]
    reason: str | None = None
    answered_at: dt.datetime | None


class SupplierOrderSendMissing(BaseModel):
    """СЦ-10: чего не хватает черновику для отправки партнёру."""

    prices: int
    date: bool


# Каналы — те же, что «отметить за контрагента» в КП (`OnBehalfChannel`)
PartnerSource = Literal["cabinet", "phone", "email", "messenger", "in_person", "paper"]
StaffSource = Literal["phone", "email", "messenger", "in_person", "paper"]


class SupplierOrderShipment(BaseModel):
    """Отгрузка партнёра: пришла из Кабинета (`cabinet`) или записана сотрудником."""

    id: str
    supplier_doc: str
    carrier: str | None = None
    tracking_number: str | None = None
    shipped_on: dt.date | None = None
    source: PartnerSource
    # внутреннее: кто у партнёра сообщил, когда и комментарий сотрудника; из Кабинета — пусто
    source_person: str | None = None
    occurred_on: dt.date | None = None
    comment: str | None = None
    recorded_by: PersonRef | None = None
    at: dt.datetime


class SupplierOrderReservedPart(BaseModel):
    """WAY-ACCEPT-2: в резерве только часть товара проекта."""

    reserved: str
    total: str
    unit: str = ""


class SupplierOrderReadyToShip(BaseModel):
    """WAY-3: проект принятого заказа, товар которого ждёт отгрузки, и кому идёт задача."""

    number: str
    path: str
    wait: Literal["contract", "invoice", "quote", "shipment"]
    can_ship: bool
    who: list[RefusalPerson] = []
    part: SupplierOrderReservedPart | None = None


class SupplierOrderDetail(SupplierOrderRow):
    ready_to_ship: list[SupplierOrderReadyToShip] = []
    note: str
    partner_note: str
    send_missing: SupplierOrderSendMissing | None = None
    price_request: SupplierOrderPriceRequestState | None = None
    sent_at: dt.datetime | None
    sent_to: str | None
    mail: SupplierOrderMail | None
    # ЗАКАЗ-2: письмо не ушло, заказ передали вручную — карточка пишет «Передан вручную»
    handed_manually: bool = False
    handed_note: str | None = None
    confirmed_at: dt.datetime | None
    # ПАРТНЁР-ЗА-2: как партнёр подтвердил и кто записал (из Кабинета — `cabinet` без автора)
    confirm_source: PartnerSource | None = None
    confirm_person: str | None = None
    confirm_occurred_on: dt.date | None = None
    confirm_comment: str | None = None
    confirmed_by: PersonRef | None = None
    shipments: list[SupplierOrderShipment] = []
    received_at: dt.datetime | None
    cancelled_at: dt.datetime | None
    cancel_reason: str | None
    lines: list[SupplierOrderLine]
    receipts: list[SupplierOrderReceipt]
    log: list[SupplierOrderLogEntry]
    rights: StockOrderRights
    # OUT-A2: что увидит партнёр после «Принять товар»
    client_receives: ClientReceives | None = None


class StockPendingReceiptLine(BaseModel):
    order_number: str
    order_path: str
    supplier: str
    expected_date: dt.date | None
    overdue: bool
    order_line_id: str
    name: str
    item: ItemRef | None = None
    article: str
    unit: str
    quantity: float
    received_quantity: float
    request: StockRequestRef | None
    tracking: TrackingClass
    requires_doc: bool


class StockDoneReceipt(BaseModel):
    id: str
    order_number: str
    order_path: str
    supplier: str
    received_at: dt.datetime
    received_by: PersonRef | None
    supplier_doc: str | None
    quantity: float
    lines: list[StockDoneReceiptLine]


class StockReceipts(BaseModel):
    pending: list[StockPendingReceiptLine]
    done: list[StockDoneReceipt]
    rights: StockRights


class StockShipmentUnit(BaseModel):
    number: str
    quantity: float


class StockShipmentLine(BaseModel):
    product_id: str
    item: ItemRef | None = None
    name: str
    quantity: float
    cell: str | None
    units: list[StockShipmentUnit]


class StockShipment(BaseModel):
    id: str
    number: str
    request: StockRequestRef
    tracking: str | None
    carrier: str | None
    note: str | None
    shipped_at: dt.datetime
    shipped_by: PersonRef | None
    lines: list[StockShipmentLine]


class StockShipmentList(BaseModel):
    items: list[StockShipment]
    rights: StockRights


class StockTraceProduct(BaseModel):
    id: str
    item: ItemRef | None = None
    name: str
    article: str


class StockTraceOrigin(BaseModel):
    received_at: dt.datetime
    supplier_doc: str | None
    order_number: str
    order_path: str
    supplier: str
    manufacturer: str | None
    doc_number: str | None
    doc_valid_until: dt.date | None
    request: StockRequestRef | None


class StockTraceDestination(BaseModel):
    shipment_number: str
    shipped_at: dt.datetime
    quantity: float
    request: StockRequestRef


class StockTraceUnit(BaseModel):
    id: str
    kind: TraceKind
    number: str
    expiry_date: dt.date | None
    quantity: float
    shipped_quantity: float
    status: Literal["in_stock", "shipped"]
    product: StockTraceProduct
    origin: StockTraceOrigin
    destinations: list[StockTraceDestination]


class StockTraceList(BaseModel):
    items: list[StockTraceUnit]


AnswerAvailability = Literal["in_stock", "to_order", "out"]
AnswerChannel = Literal["email", "phone", "messenger", "paper"]


class PriceRequestLine(BaseModel):
    id: str
    line_id: str | None
    name: str
    article: str
    quantity: float
    unit: str
    answer_price: str | None
    answer_lead_days: int | None
    answer_availability: AnswerAvailability | None
    answer_analogue: str | None
    answer_no_offer: bool


class PriceRequestAnswerSource(BaseModel):
    """Ответ внёс сотрудник за партнёра: как пришёл ответ, от кого, когда и кто записал."""

    channel: AnswerChannel
    from_name: str
    occurred_on: dt.date | None
    recorded_by: PersonRef | None


class PriceRequest(BaseModel):
    id: str
    supplier: StockSupplierRef
    request: str | None
    order: str | None = None
    requested_at: dt.datetime
    requested_by: PersonRef | None
    to_email: str
    subject: str
    note: str | None
    status: Literal["sent", "failed"]
    error: str | None
    answered_at: dt.datetime | None
    answered_by: PersonRef | None
    answer_note: str | None
    answer_currency: str | None
    answer_source: PriceRequestAnswerSource | None
    lines: list[PriceRequestLine]


class PriceRequestList(BaseModel):
    items: list[PriceRequest]


# --- запросы -----------------------------------------------------------------------------------

_STRICT = ConfigDict(extra="forbid")


class StockAdjustIn(BaseModel):
    model_config = _STRICT

    product_id: str = Field(pattern=DIGITS, max_length=12)
    quantity: float = Field(ge=-10_000_000, le=10_000_000, allow_inf_nan=False)
    cell: str | None = Field(default=None, max_length=32)
    note: str | None = Field(default=None, max_length=500)


class StockReserveIn(BaseModel):
    model_config = _STRICT

    quantity: float = Field(gt=0, le=10_000_000, allow_inf_nan=False)


class SupplierOrderLineIn(BaseModel):
    model_config = _STRICT

    id: str | None = Field(default=None, pattern=DIGITS, max_length=12)
    product_id: str = Field(pattern=DIGITS, max_length=12)
    name: str | None = Field(default=None, max_length=500)
    article: str | None = Field(default=None, max_length=120)
    unit: str | None = Field(default=None, max_length=32)
    quantity: float = Field(gt=0, le=10_000_000, allow_inf_nan=False)
    unit_price: str | None = Field(default=None, pattern=DECIMAL, max_length=20)
    request: str | None = Field(default=None, min_length=1, max_length=40)
    line_id: str | None = Field(default=None, pattern=DIGITS, max_length=12)


class SupplierOrderCreate(BaseModel):
    model_config = _STRICT

    supplier_id: str = Field(pattern=DIGITS, max_length=12)
    expected_date: dt.date | None = None
    note: str | None = Field(default=None, max_length=5000)
    partner_note: str | None = Field(default=None, max_length=5000)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    lines: list[SupplierOrderLineIn] = Field(min_length=1, max_length=200)


class SupplierOrderFromRequest(BaseModel):
    model_config = _STRICT

    request: str = Field(min_length=1, max_length=40)
    supplier_id: str = Field(pattern=DIGITS, max_length=12)


class SupplierOrderPatch(BaseModel):
    model_config = _STRICT

    supplier_id: str | None = Field(default=None, pattern=DIGITS, max_length=12)
    expected_date: dt.date | None = None
    note: str | None = Field(default=None, max_length=5000)
    partner_note: str | None = Field(default=None, max_length=5000)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    lines: list[SupplierOrderLineIn] | None = Field(default=None, min_length=1, max_length=200)


class PartnerNameIn(BaseModel):
    """«Как назвать партнёру»: название и артикул, подтверждённые сотрудником."""

    model_config = _STRICT

    line_id: str = Field(pattern=DIGITS, max_length=12)
    name: str = Field(min_length=1, max_length=500)
    article: str | None = Field(default=None, max_length=120)


class SupplierOrderSendIn(BaseModel):
    model_config = _STRICT

    to_email: str | None = Field(default=None, pattern=EMAIL, max_length=254)
    partner_names: list[PartnerNameIn] | None = Field(
        default=None,
        max_length=200,
        description=(
            "Названия для партнёра строк заказа (`line_id` — строка заказа), чьё название "
            "взято из слов клиента; строка без названия не уходит (409 `PARTNER_NAME_REQUIRED`)"
        ),
    )


class SupplierOrderPriceRequestIn(BaseModel):
    """«Запросить цену» из черновика заказа (СЦ-10): без `line_ids` — все строки без цены."""

    model_config = _STRICT

    line_ids: list[Annotated[str, Field(pattern=r"^[0-9]+$")]] | None = Field(
        default=None, min_length=1, max_length=100
    )
    note: str | None = Field(default=None, max_length=1000)
    to_email: str | None = Field(default=None, pattern=EMAIL, max_length=254)


class SupplierOrderConfirmIn(BaseModel):
    model_config = _STRICT

    expected_date: dt.date | None = None
    # ЗАКАЗ-2: письмо партнёру не ушло — как он получил заказ; «по почте» не предлагается
    delivery: Literal["manual"] | None = None
    delivery_note: str | None = Field(default=None, max_length=300)
    # ПАРТНЁР-ЗА-2: как партнёр подтвердил; записывает сотрудник и при открытом Кабинете
    source: StaffSource | None = None
    # с `source` обязательны person и occurred_on (не позже сегодня); comment — внутренний
    person: str | None = Field(default=None, max_length=200)
    occurred_on: dt.date | None = None
    comment: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _attribution(self) -> "SupplierOrderConfirmIn":
        if self.source and (not (self.person or "").strip() or self.occurred_on is None):
            raise ValueError("person and occurred_on are required with source")
        return self


class SupplierOrderShipIn(BaseModel):
    """«Партнёр отгрузил»: накладная, перевозчик, трек, дата отгрузки и источник."""

    model_config = _STRICT

    supplier_doc: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    source: StaffSource
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    occurred_on: dt.date
    comment: str | None = Field(default=None, max_length=2000)
    carrier: str | None = Field(default=None, max_length=120)
    tracking_number: str | None = Field(default=None, max_length=120)
    shipped_on: dt.date | None = None
    note: str | None = Field(default=None, max_length=500)


class SupplierOrderExpectedDateIn(BaseModel):
    """ORDER-DATE-1: новая ожидаемая дата и причина (кто сообщил и почему)."""

    model_config = _STRICT

    expected_date: dt.date
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class SupplierOrderCancelIn(BaseModel):
    model_config = _STRICT

    # Причина отмены обязательна на сервере (ЗАКАЗ-2): пустая и из пробелов отклоняются
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ReceiptLineIn(BaseModel):
    model_config = _STRICT

    order_line_id: str = Field(pattern=DIGITS, max_length=12)
    quantity: float = Field(gt=0, le=10_000_000, allow_inf_nan=False)
    cell: str | None = Field(default=None, max_length=32)
    # ADR-0021: по классу категории; обязательность и число серийных проверяет ERP.
    serials: list[Serial] | None = Field(default=None, max_length=1000)
    lot: str | None = Field(default=None, max_length=100)
    expiry_date: dt.date | None = None
    doc_number: str | None = Field(default=None, max_length=100)
    doc_valid_until: dt.date | None = None


class SupplierOrderReceiptIn(BaseModel):
    model_config = _STRICT

    lines: list[ReceiptLineIn] = Field(min_length=1, max_length=200)
    supplier_doc: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=500)


class ShipUnitIn(BaseModel):
    model_config = _STRICT

    unit_id: str = Field(pattern=DIGITS, max_length=12)
    quantity: float = Field(default=1, gt=0, le=10_000_000, allow_inf_nan=False)


class ShipLineIn(BaseModel):
    model_config = _STRICT

    reservation_id: str = Field(pattern=DIGITS, max_length=12)
    quantity: float = Field(gt=0, le=10_000_000, allow_inf_nan=False)
    units: list[ShipUnitIn] | None = Field(default=None, max_length=1000)


class StockShipIn(BaseModel):
    model_config = _STRICT

    request: str = Field(min_length=1, max_length=40)
    lines: list[ShipLineIn] = Field(min_length=1, max_length=100)
    tracking: str | None = Field(default=None, max_length=128)
    carrier: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=500)


class PriceRequestIn(BaseModel):
    model_config = _STRICT

    supplier_id: str = Field(pattern=DIGITS, max_length=12)
    line_ids: list[Annotated[str, Field(pattern=DIGITS, max_length=12)]] = Field(
        min_length=1, max_length=100
    )
    note: str | None = Field(default=None, max_length=1000)
    to_email: str | None = Field(default=None, pattern=EMAIL, max_length=254)
    partner_names: list[PartnerNameIn] | None = Field(
        default=None,
        max_length=100,
        description=(
            "Подтверждённые сотрудником названия для партнёра. Строка без карточки "
            "без названия не уходит (409 `PARTNER_NAME_REQUIRED`); слова клиента сами не попадают."
        ),
    )


class PriceRequestPreviewLine(BaseModel):
    line_id: str
    name: str | None = Field(description="Как увидит партнёр; null — не названа, отправить нельзя")
    article: str
    source: Literal["card", "staff", "missing"] = Field(
        description="card — карточка каталога; staff — подтверждено сотрудником; missing — нет"
    )
    client_name: str = Field(
        description="Слова клиента из заявки — только сотруднику, партнёру не уходят"
    )
    quantity: float
    unit: str


class PriceRequestPreview(BaseModel):
    subject: str
    supplier: StockSupplierRef
    to_email: str
    note: str | None = Field(description="Заметка партнёру ровно так, как уйдёт")
    ready: bool = Field(description="У каждой строки есть название для партнёра")
    lines: list[PriceRequestPreviewLine]


class PriceRequestAnswerIn(BaseModel):
    model_config = _STRICT

    note: str | None = Field(default=None, max_length=1000)


class PriceRequestAnswerLineIn(BaseModel):
    model_config = _STRICT

    id: str = Field(pattern=DIGITS, max_length=12, description="Строка запроса")
    unit_price: str | None = Field(default=None, pattern=r"^[0-9]+(\.[0-9]{1,2})?$", max_length=16)
    lead_days: int | None = Field(default=None, ge=0, le=3650)
    availability: AnswerAvailability | None = None
    analogue: str | None = Field(default=None, max_length=300)
    no_offer: bool = False


class PriceRequestAnswerOnBehalfIn(BaseModel):
    """«Внести ответ партнёра»: строки как в кабинете партнёра и откуда пришёл ответ."""

    model_config = _STRICT

    lines: list[PriceRequestAnswerLineIn] = Field(min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=1000)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    valid_until: dt.date | None = None
    channel: AnswerChannel
    from_name: str = Field(min_length=1, max_length=200)
    occurred_on: dt.date


# --- перевод ответов ERP -----------------------------------------------------------------------


def prices_visible(fields: Collection[str], access: Mapping[str, str]) -> bool:
    """Цены поставщиков: `supplier_prices`, `cost_margin` или зона товаров (как в расчёте)."""
    return "supplier_prices" in fields or "cost_margin" in fields or "goods" in zones_of(access)


def _id(value: Any) -> str | None:
    return None if value is None else str(value)


def stock_path(number: str) -> str:
    return f"/erp/stock/{segment(number)}"


def request_ref(raw: Mapping[str, Any] | None) -> StockRequestRef | None:
    """Заявка — расчёт (рабочее место снабжения), проект — карточка проекта в EDS.
    Вид — по стадии сделки ERP (`stage_code`), не по обозначению номера."""
    if not isinstance(raw, Mapping) or not raw.get("number"):
        return None
    number = str(raw["number"])
    stage = raw.get("stage_code")
    is_project = isinstance(stage, str) and deal_kind(deal_step({"stage_code": stage})) == "project"
    path = f"/eds/projects/{segment(number)}" if is_project else f"/erp/calc/{segment(number)}"
    return StockRequestRef(number=number, client=raw.get("client_name"), path=path)


def _require_ref(raw: Mapping[str, Any] | None) -> StockRequestRef:
    ref = request_ref(raw)
    if ref is None:
        # Заявка без номера (старые сделки) в складских экранах не встречается.
        number = f"#{raw['id']}" if isinstance(raw, Mapping) and raw.get("id") else "—"
        return StockRequestRef(
            number=number,
            client=raw.get("client_name") if isinstance(raw, Mapping) else None,
            path="/erp/requests",
        )
    return ref


def to_row(raw: Mapping[str, Any]) -> StockRow:
    return StockRow(
        product_id=str(raw["product_id"]),
        # ЕД-4: старая ERP без `item` — ссылка из полей строки, без фото
        item=item_ref(raw.get("item"))
        or ItemRef(
            id=str(raw["product_id"]), name=raw["name"], sku="", kind="goods", thumbnail=None
        ),
        name=raw["name"],
        article=raw.get("article") or "",
        unit=raw.get("unit") or "",
        on_hand=raw["on_hand"],
        reserved=raw["reserved"],
        free=raw["free"],
        incoming=raw["incoming"],
        next_expected=raw.get("next_expected"),
        cells=[StockCell(cell=c.get("cell"), on_hand=c["on_hand"]) for c in raw.get("cells") or []],
    )


def to_rights(raw: Mapping[str, Any]) -> StockRights:
    return StockRights(manage=bool(raw.get("manage")), ship=bool(raw.get("ship")))


def to_balances(raw: Mapping[str, Any]) -> StockBalanceList:
    return StockBalanceList(
        items=[to_row(row) for row in raw.get("results", [])],
        rights=to_rights(raw.get("rights") or {}),
    )


def to_reservation(raw: Mapping[str, Any]) -> StockReservation:
    return StockReservation(
        id=str(raw["id"]),
        product_id=str(raw["product_id"]),
        product_name=raw["product_name"],
        item=item_ref(raw.get("item")),
        request=_require_ref(raw.get("deal")),
        line_id=_id(raw.get("quote_item_id")),
        quantity=raw["quantity"],
        shipped_quantity=raw["shipped_quantity"],
        remaining=raw["remaining"],
        status=raw["status"],
        created_at=raw["created_at"],
        created_by=person_of(raw.get("created_by"), raw.get("created_by_name")),
        tracking=raw.get("tracking") or "none",
        units=[
            StockTraceUnitRef(
                id=str(u["id"]),
                kind=u["kind"],
                number=u["number"],
                expiry_date=u.get("expiry_date"),
                available=u["available"],
            )
            for u in raw.get("units") or []
        ],
    )


def _offer(raw: Any) -> SupplierOrderLineOffer | None:
    if not isinstance(raw, Mapping):
        return None
    return SupplierOrderLineOffer(
        incoterms=raw.get("incoterms"),
        valid_until=raw.get("valid_until"),
        expired=bool(raw.get("expired")),
    )


def _receipt_line(rl: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "name": rl["name"],
        "item": item_ref(rl.get("item")),
        "quantity": rl["quantity"],
        "cell": rl.get("cell"),
        "units": list(rl.get("units") or []),
        "expiry_date": rl.get("expiry_date"),
        "doc_number": rl.get("doc_number"),
        "doc_valid_until": rl.get("doc_valid_until"),
    }


def to_product(raw: Mapping[str, Any]) -> StockProduct:
    base = to_row(raw)
    return StockProduct(
        **base.model_dump(),
        reservations=[to_reservation(r) for r in raw.get("reservations") or []],
        incoming_orders=[
            StockIncomingOrder(
                number=o["number"],
                status=o["status"],
                supplier=o["supplier_name"],
                expected_date=o.get("expected_date"),
                quantity_left=o["quantity_left"],
                path=stock_path(o["number"]),
            )
            for o in raw.get("incoming_orders") or []
        ],
        movements=[
            StockMovement(
                kind=m["kind"],
                quantity=m["quantity"],
                cell=m.get("cell"),
                at=m["at"],
                by=person_of(m.get("by"), m.get("by_name")),
                note=m.get("note"),
            )
            for m in raw.get("movements") or []
        ],
        rights=to_rights(raw.get("rights") or {}),
    )


def to_suppliers(raw: Mapping[str, Any]) -> StockSupplierList:
    return StockSupplierList(
        items=[
            StockSupplierItem(
                id=str(s["id"]), name=s["name"], inn=s.get("inn"), email=s.get("email")
            )
            for s in raw.get("results", [])
        ]
    )


def _order_rights(raw: Mapping[str, Any], prices: bool) -> StockOrderRights:
    rights = raw or {}
    return StockOrderRights(
        manage=bool(rights.get("manage")),
        ship=bool(rights.get("ship")),
        prices=bool(rights.get("prices")) and prices,
    )


def _row_data(raw: Mapping[str, Any], prices: bool) -> dict[str, Any]:
    supplier = raw["supplier"]
    return {
        "number": raw["number"],
        "status": raw["status"],
        "mail_state": raw.get("mail_state") if raw.get("mail_state") in _MAIL_STATES else None,
        "supplier": (
            StockSupplierRef(
                id=str(supplier["id"]), name=supplier["name"], email=supplier.get("email")
            )
            if supplier
            else None
        ),
        "expected_date": raw.get("expected_date"),
        "overdue": bool(raw.get("overdue")),
        "days_overdue": raw.get("days_overdue"),
        "currency": raw.get("currency"),
        "lines_count": raw["lines_count"],
        "quantity": raw["quantity"],
        "received_quantity": raw["received_quantity"],
        "receipt_state": raw["receipt_state"],
        "total": raw.get("total") if prices else None,
        "requests": [
            r for r in (request_ref(p) for p in raw.get("projects") or []) if r is not None
        ],
        "created_at": raw["created_at"],
        "created_by": person_of(raw.get("created_by"), raw.get("created_by_name")),
        "actions": SupplierOrderActions(
            **{
                **raw["actions"],
                "request_price": bool(raw["actions"].get("request_price")),
                "resend": bool(raw["actions"].get("resend")),
                "ship": bool(raw["actions"].get("ship")),
                "reschedule": bool(raw["actions"].get("reschedule")),
            }
        ),
        "path": stock_path(raw["number"]),
    }


def to_order_row(raw: Mapping[str, Any], prices: bool) -> SupplierOrderRow:
    return SupplierOrderRow(**_row_data(raw, prices))


def to_order_list(raw: Mapping[str, Any], prices: bool) -> SupplierOrderList:
    return SupplierOrderList(
        items=[to_order_row(row, prices) for row in raw.get("results", [])],
        rights=_order_rights(raw.get("rights") or {}, prices),
    )


_MAIL_STATES = ("queued", "sent", "failed")
_REASON = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _order_mail(raw: Any) -> SupplierOrderMail | None:
    if not isinstance(raw, Mapping) or raw.get("state") not in ("queued", "sent", "failed"):
        return None
    reason = raw.get("reason")
    return SupplierOrderMail(
        state=raw["state"],
        reason=reason if isinstance(reason, str) and _REASON.match(reason) else None,
    )


def _send_missing(raw: Any) -> SupplierOrderSendMissing | None:
    if not isinstance(raw, Mapping):
        return None
    return SupplierOrderSendMissing(prices=int(raw.get("prices") or 0), date=bool(raw.get("date")))


def _price_request_state(raw: Any) -> SupplierOrderPriceRequestState | None:
    if not isinstance(raw, Mapping):
        return None
    return SupplierOrderPriceRequestState(
        id=str(raw["id"]),
        requested_at=raw["requested_at"],
        status=raw["status"],
        reason=raw.get("reason") or None,
        answered_at=raw.get("answered_at"),
    )


def _ready_to_ship(row: Mapping[str, Any]) -> SupplierOrderReadyToShip:
    number = segment(row["number"])
    # без договора или счёта не отгрузить: выход — проект, а пока его нет — расчёт заявки
    path = {
        "shipment": f"/erp/stock?view=shipments&request={number}",
        "quote": f"/erp/calc/{number}",
    }.get(row["wait"], f"/eds/projects/{number}")
    return SupplierOrderReadyToShip(
        number=row["number"],
        path=path,
        wait=row["wait"],
        can_ship=bool(row.get("can_ship")),
        who=who_can_of(row.get("who")) or [],
        part=row.get("part"),
    )


def _shipping_hints(raw: Mapping[str, Any]) -> list[SupplierOrderReadyToShip]:
    """Ждущие подписи приходят из ERP отдельным списком: на экране список один, договор первым."""
    unsigned = [
        {**row, "wait": "contract" if row.get("is_project", True) else "quote"}
        for row in raw.get("awaiting_contract") or []
    ]
    return [_ready_to_ship(row) for row in [*unsigned, *(raw.get("ready_to_ship") or [])]]


def to_order(raw: Mapping[str, Any], prices: bool) -> SupplierOrderDetail:
    receives = raw.get("client_receives")
    return SupplierOrderDetail(
        **_row_data(raw, prices),
        client_receives=ClientReceives.model_validate(receives) if receives else None,
        note=raw.get("note") or "",
        partner_note=raw.get("partner_note") or "",
        send_missing=_send_missing(raw.get("send_missing")),
        price_request=_price_request_state(raw.get("price_request")),
        sent_at=raw.get("sent_at"),
        sent_to=raw.get("sent_to"),
        mail=_order_mail(raw.get("mail")),
        handed_manually=bool(raw.get("handed_manually")),
        handed_note=raw.get("handed_note") or None,
        confirmed_at=raw.get("confirmed_at"),
        confirm_source=raw.get("confirm_source"),
        confirm_person=raw.get("confirm_person"),
        confirm_occurred_on=raw.get("confirm_occurred_on"),
        confirm_comment=raw.get("confirm_comment"),
        confirmed_by=person_of(raw.get("confirmed_by"), None),
        shipments=[
            SupplierOrderShipment(
                id=str(n["id"]),
                supplier_doc=n["supplier_doc"],
                carrier=n.get("carrier"),
                tracking_number=n.get("tracking_number"),
                shipped_on=n.get("shipped_on"),
                source=n["source"],
                source_person=n.get("source_person"),
                occurred_on=n.get("occurred_on"),
                comment=n.get("comment"),
                recorded_by=person_of(n.get("recorded_by"), None),
                at=n["at"],
            )
            for n in raw.get("shipments") or []
        ],
        received_at=raw.get("received_at"),
        cancelled_at=raw.get("cancelled_at"),
        cancel_reason=raw.get("cancel_reason"),
        ready_to_ship=_shipping_hints(raw),
        lines=[
            SupplierOrderLine(
                id=str(line["id"]),
                position=line["position"],
                product_id=_id(line.get("product_id")),
                item=item_ref(line.get("item")),
                name=line["name"],
                article=line.get("article") or "",
                unit=line.get("unit") or "",
                quantity=line["quantity"],
                received_quantity=line["received_quantity"],
                unit_price=line.get("unit_price") if prices else None,
                line_total=line.get("line_total") if prices else None,
                request=request_ref(line.get("deal")),
                line_id=_id(line.get("quote_item_id")),
                offer=_offer(line.get("offer")),
                price_from_calc=bool(line.get("price_from_calc")),
                tracking=line.get("tracking") or "none",
                requires_doc=bool(line.get("requires_doc")),
                needs_partner_name=bool(line.get("needs_partner_name")),
            )
            for line in raw.get("lines") or []
        ],
        receipts=[
            SupplierOrderReceipt(
                id=str(r["id"]),
                received_at=r["received_at"],
                received_by=person_of(r.get("received_by"), r.get("received_by_name")),
                supplier_doc=r.get("supplier_doc"),
                note=r.get("note"),
                lines=[
                    SupplierOrderReceiptLine(
                        order_line_id=str(rl["order_line_id"]), **_receipt_line(rl)
                    )
                    for rl in r.get("lines") or []
                ],
            )
            for r in raw.get("receipts") or []
        ],
        log=[
            SupplierOrderLogEntry(
                kind=e["kind"],
                at=e["at"],
                by=person_of(e.get("by"), e.get("by_name")),
                detail=e.get("detail"),
            )
            for e in raw.get("log") or []
        ],
        rights=_order_rights(raw.get("rights") or {}, prices),
    )


def to_receipts(raw: Mapping[str, Any]) -> StockReceipts:
    return StockReceipts(
        pending=[
            StockPendingReceiptLine(
                order_number=p["order_number"],
                order_path=stock_path(p["order_number"]),
                supplier=p["supplier_name"],
                expected_date=p.get("expected_date"),
                overdue=bool(p.get("overdue")),
                order_line_id=str(p["order_line_id"]),
                name=p["name"],
                item=item_ref(p.get("item")),
                article=p.get("article") or "",
                unit=p.get("unit") or "",
                quantity=p["quantity"],
                received_quantity=p["received_quantity"],
                request=request_ref(p.get("deal")),
                tracking=p.get("tracking") or "none",
                requires_doc=bool(p.get("requires_doc")),
            )
            for p in raw.get("pending") or []
        ],
        done=[
            StockDoneReceipt(
                id=str(d["id"]),
                order_number=d["order_number"],
                order_path=stock_path(d["order_number"]),
                supplier=d["supplier_name"],
                received_at=d["received_at"],
                received_by=person_of(d.get("received_by"), d.get("received_by_name")),
                supplier_doc=d.get("supplier_doc"),
                quantity=d["quantity"],
                lines=[StockDoneReceiptLine(**_receipt_line(x)) for x in d.get("lines") or []],
            )
            for d in raw.get("done") or []
        ],
        rights=to_rights(raw.get("rights") or {}),
    )


def to_shipment(raw: Mapping[str, Any]) -> StockShipment:
    return StockShipment(
        id=str(raw["id"]),
        number=raw["number"],
        request=_require_ref(raw.get("deal")),
        tracking=raw.get("tracking"),
        carrier=raw.get("carrier"),
        note=raw.get("note"),
        shipped_at=raw["shipped_at"],
        shipped_by=person_of(raw.get("shipped_by"), raw.get("shipped_by_name")),
        lines=[
            StockShipmentLine(
                product_id=str(x["product_id"]),
                item=item_ref(x.get("item")),
                name=x["name"],
                quantity=x["quantity"],
                cell=x.get("cell"),
                units=[
                    StockShipmentUnit(number=u["number"], quantity=u["quantity"])
                    for u in x.get("units") or []
                ],
            )
            for x in raw.get("lines") or []
        ],
    )


def to_trace(raw: Mapping[str, Any]) -> StockTraceList:
    """Поиск по серийному или партии: номера заказов и проектов вместо внутренних id."""
    items = []
    for u in raw.get("results") or []:
        origin = u["origin"]
        items.append(
            StockTraceUnit(
                id=str(u["id"]),
                kind=u["kind"],
                number=u["number"],
                expiry_date=u.get("expiry_date"),
                quantity=u["quantity"],
                shipped_quantity=u["shipped_quantity"],
                status=u["status"],
                product=StockTraceProduct(
                    id=str(u["product"]["id"]),
                    item=item_ref(u["product"].get("item")),
                    name=u["product"]["name"],
                    article=u["product"].get("article") or "",
                ),
                origin=StockTraceOrigin(
                    received_at=origin["received_at"],
                    supplier_doc=origin.get("supplier_doc"),
                    order_number=origin["order_number"],
                    order_path=stock_path(origin["order_number"]),
                    supplier=origin["supplier_name"],
                    manufacturer=origin.get("manufacturer"),
                    doc_number=origin.get("doc_number"),
                    doc_valid_until=origin.get("doc_valid_until"),
                    request=request_ref(origin.get("deal")),
                ),
                destinations=[
                    StockTraceDestination(
                        shipment_number=d["shipment_number"],
                        shipped_at=d["shipped_at"],
                        quantity=d["quantity"],
                        request=_require_ref(d.get("deal")),
                    )
                    for d in u.get("destinations") or []
                ],
            )
        )
    return StockTraceList(items=items)


def to_shipments(raw: Mapping[str, Any]) -> StockShipmentList:
    return StockShipmentList(
        items=[to_shipment(s) for s in raw.get("results", [])],
        rights=to_rights(raw.get("rights") or {}),
    )


def to_price_request_preview(raw: Mapping[str, Any]) -> PriceRequestPreview:
    supplier = raw["supplier"]
    return PriceRequestPreview(
        subject=raw["subject"],
        supplier=StockSupplierRef(id=str(supplier["id"]), name=supplier["name"]),
        to_email=raw.get("to_email") or "",
        note=raw.get("note"),
        ready=bool(raw["ready"]),
        lines=[
            PriceRequestPreviewLine(
                line_id=str(x["quote_item_id"]),
                name=x.get("name"),
                article=x.get("article") or "",
                source=x["source"],
                client_name=x.get("client_name") or "",
                quantity=x["quantity"],
                unit=x.get("unit") or "",
            )
            for x in raw.get("lines") or []
        ],
    )


def _answer_source(raw: Any) -> PriceRequestAnswerSource | None:
    if not isinstance(raw, Mapping):
        return None
    return PriceRequestAnswerSource(
        channel=raw["channel"],
        from_name=raw.get("from_name") or "",
        occurred_on=raw.get("occurred_on"),
        recorded_by=person_of(raw.get("recorded_by"), raw.get("recorded_by_name")),
    )


def to_price_request(raw: Mapping[str, Any], *, show_prices: bool = False) -> PriceRequest:
    supplier = raw["supplier"]
    return PriceRequest(
        id=str(raw["id"]),
        supplier=StockSupplierRef(id=str(supplier["id"]), name=supplier["name"]),
        request=raw.get("deal_number"),
        order=raw.get("supplier_order_number"),
        requested_at=raw["requested_at"],
        requested_by=person_of(raw.get("requested_by"), raw.get("requested_by_name")),
        to_email=raw["to_email"],
        subject=raw["subject"],
        note=raw.get("note"),
        status=raw["status"],
        error=raw.get("error"),
        answered_at=raw.get("answered_at"),
        answered_by=person_of(raw.get("answered_by"), raw.get("answered_by_name")),
        answer_note=raw.get("answer_note"),
        answer_currency=raw.get("answer_currency"),
        answer_source=_answer_source(raw.get("answer_source")),
        lines=[
            PriceRequestLine(
                id=str(x["id"]),
                line_id=_id(x.get("quote_item_id")),
                name=x["name"],
                article=x.get("article") or "",
                quantity=x["quantity"],
                unit=x.get("unit") or "",
                answer_price=x.get("answer_price") if show_prices else None,
                answer_lead_days=x.get("answer_lead_days"),
                answer_availability=x.get("answer_availability"),
                answer_analogue=x.get("answer_analogue"),
                answer_no_offer=bool(x.get("answer_no_offer")),
            )
            for x in raw.get("lines") or []
        ],
    )
