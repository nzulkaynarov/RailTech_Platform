"""Закупки для Платформы (D2-2, SPEC-v3 §7.4 «Склад»): `/api/v1/stock/orders*`, `receipts`, `price-requests*`, `overdue`.

Тонкие обёртки: проверить тело → вызвать одну функцию `supply.services` → вернуть. Право мутации объявлено на вьюхе
(`supply.manage`), чтение — сотрудник компании; цены поставщиков режет сервис (`quote.view_cost_margin` или зона товаров).
Отказ — `{"detail": "<CODE>"}` со статусом из `StockError`.
"""

from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from inventory.access import StockError
from inventory.serializers import StockErrorSerializer
from inventory.services import overview
from inventory.services.trace import ReceiptTracking
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from supply.models import PriceRequest, SupplierOrder
from supply.serializers import (
    OrderCancelInSerializer,
    OrderConfirmInSerializer,
    OrderCreateInSerializer,
    OrderDetailSerializer,
    OrderExpectedDateInSerializer,
    OrderFromDealInSerializer,
    OrderListSerializer,
    OrderPatchInSerializer,
    OrderPriceRequestInSerializer,
    OrderSendInSerializer,
    OrderShipInSerializer,
    OverdueListSerializer,
    PriceRequestAnswerInSerializer,
    PriceRequestAnswerOnBehalfInSerializer,
    PriceRequestInSerializer,
    PriceRequestListSerializer,
    PriceRequestPreviewSerializer,
    PriceRequestSerializer,
    ReceiptInSerializer,
    ReceiptsSerializer,
    SupplyTaskListSerializer,
)
from supply.services import orders, price_requests, tasks

from core.permissions import RoleGatedViewMixin
from crm.serializers.document_links import DocumentClientLinksSerializer

TAGS = ["Stock"]
ERRORS = {
    400: OpenApiResponse(StockErrorSerializer, description="Тело не прошло проверку"),
    403: OpenApiResponse(StockErrorSerializer, description="Нет права, не сотрудник или нет права на цены поставщиков"),
    404: OpenApiResponse(StockErrorSerializer, description="Заказа, строки, поставщика или заявки нет"),
    409: OpenApiResponse(
        StockErrorSerializer,
        description="Состояние не позволяет (недопустимый переход статуса, нет адреса, письмо не ушло — `EMAIL_FAILED`, мало товара, "
        "нет цены или ожидаемой даты — `ORDER_INCOMPLETE`)",
    ),
}
READ_ERRORS = {403: ERRORS[403], 404: ERRORS[404]}
ORDER_STATUS_PARAM = OpenApiParameter(
    "status", str, enum=["draft", "sent", "confirmed", "received", "cancelled"], description="Статус заказа"
)


def fail(exc: StockError) -> Response:
    return Response({"detail": exc.code, **exc.extra}, status=exc.status)


def invalid(serializer) -> Response:
    return Response({"detail": "VALIDATION_FAILED", "fields": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)


def _int(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _line_inputs(rows) -> list[orders.LineInput]:
    return [
        orders.LineInput(
            id=row.get("id"),
            product_id=row["product_id"],
            name=row.get("name", ""),
            article=row.get("article", ""),
            unit=row.get("unit", ""),
            quantity=row["quantity"],
            unit_price=row.get("unit_price"),
            price_given="unit_price" in row,
            deal_id=row.get("deal_id"),
            quote_item_id=row.get("quote_item_id"),
            link_given="deal_id" in row or "quote_item_id" in row,
        )
        for row in rows
    ]


class OrderListView(RoleGatedViewMixin, APIView):
    """GET/POST /api/v1/stock/orders/ — заказы поставщикам; POST — создать черновик."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_orders_list",
        summary="Заказы поставщикам",
        tags=TAGS,
        parameters=[
            ORDER_STATUS_PARAM,
            OpenApiParameter("supplier_id", int),
            OpenApiParameter("q", str, description="Номер, поставщик, название позиции"),
            OpenApiParameter("number", str, description="Точный номер заказа поставщику (PO-2026-001)"),
            OpenApiParameter("overdue", bool, description="Только просроченные"),
        ],
        responses={200: OrderListSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        params = request.query_params
        try:
            return Response(
                orders.list_orders(
                    request.user,
                    status=params.get("status", ""),
                    supplier_id=_int(params.get("supplier_id")),
                    q=params.get("q", "")[:200],
                    number=params.get("number", "")[:32],
                    overdue=str(params.get("overdue", "")).lower() in ("1", "true", "yes"),
                )
            )
        except StockError as exc:
            return fail(exc)

    @extend_schema(
        operation_id="stock_order_create",
        summary="Создать заказ поставщику (черновик)",
        tags=TAGS,
        request=OrderCreateInSerializer,
        responses={201: OrderDetailSerializer, **ERRORS},
    )
    def post(self, request):
        serializer = OrderCreateInSerializer(data=request.data)
        if not serializer.is_valid():
            return invalid(serializer)
        data = serializer.validated_data
        try:
            order = orders.create_order(
                request.user,
                orders.OrderInput(
                    supplier_id=data["supplier_id"],
                    expected_date=data.get("expected_date"),
                    expected_given=True,
                    note=data.get("note", ""),
                    partner_note=data.get("partner_note", ""),
                    currency=data.get("currency") or None,
                    lines=_line_inputs(data["lines"]),
                ),
            )
            return Response(orders.present_detail(request.user, order), status=status.HTTP_201_CREATED)
        except StockError as exc:
            return fail(exc)


class OrderFromDealView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/orders/from-deal/ — черновик ЗП на дефицит проекта."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_from_deal",
        summary="Черновик заказа на дефицит проекта",
        tags=TAGS,
        request=OrderFromDealInSerializer,
        responses={201: OrderDetailSerializer, **ERRORS},
    )
    def post(self, request):
        serializer = OrderFromDealInSerializer(data=request.data)
        if not serializer.is_valid():
            return invalid(serializer)
        data = serializer.validated_data
        try:
            order = orders.create_from_deal(request.user, data["deal_id"], data["supplier_id"])
            return Response(orders.present_detail(request.user, order), status=status.HTTP_201_CREATED)
        except StockError as exc:
            return fail(exc)


class OrderView(RoleGatedViewMixin, APIView):
    """GET/PATCH /api/v1/stock/orders/<id>/ — карточка заказа; правка (состав — только в черновике)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"PATCH": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_detail",
        summary="Заказ поставщику",
        tags=TAGS,
        responses={200: OrderDetailSerializer, **READ_ERRORS},
    )
    def get(self, request, order_id: int):
        try:
            return Response(orders.get_order(request.user, order_id))
        except StockError as exc:
            return fail(exc)

    @extend_schema(
        operation_id="stock_order_update",
        summary="Изменить заказ (состав и ожидаемая дата — в черновике; примечание — пока заказ не закрыт)",
        description="Дата отправленного или подтверждённого заказа меняется только POST …/expected-date/ (409 `EXPECTED_DATE_BY_ACTION`).",
        tags=TAGS,
        request=OrderPatchInSerializer,
        responses={200: OrderDetailSerializer, **ERRORS},
    )
    def patch(self, request, order_id: int):
        serializer = OrderPatchInSerializer(data=request.data)
        if not serializer.is_valid():
            return invalid(serializer)
        data = serializer.validated_data
        try:
            order = orders.update_order(
                request.user,
                order_id,
                orders.OrderInput(
                    supplier_id=data.get("supplier_id"),
                    expected_date=data.get("expected_date"),
                    expected_given="expected_date" in data,
                    note=data.get("note"),
                    partner_note=data.get("partner_note"),
                    currency=data.get("currency") if "currency" in data else None,
                    lines=_line_inputs(data["lines"]) if "lines" in data else None,
                ),
            )
            return Response(orders.present_detail(request.user, order))
        except StockError as exc:
            return fail(exc)


class OrderSendView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/orders/<id>/send/ — отправить поставщику письмом (черновик → отправлен)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_send",
        summary="Отправить заказ поставщику (письмо)",
        tags=TAGS,
        request=OrderSendInSerializer,
        responses={200: OrderDetailSerializer, **ERRORS},
    )
    def post(self, request, order_id: int):
        serializer = OrderSendInSerializer(data=request.data or {})
        if not serializer.is_valid():
            return invalid(serializer)
        try:
            given = {
                row["line_id"]: {"name": row["name"], "article": row["article"]}
                for row in serializer.validated_data.get("partner_names", [])
            }
            order = orders.send_order(
                request.user, order_id, to_email=serializer.validated_data["to_email"], partner_names=given
            )
            return Response(orders.present_detail(request.user, order))
        except StockError as exc:
            return fail(exc)


class OrderPriceRequestView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/orders/<id>/price-request/ — «Запросить цену» из черновика заказа (СЦ-10)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_price_request",
        summary="Запросить цену у партнёра по строкам черновика без цены",
        description=(
            "Строки без цены (или `line_ids`) уходят партнёру заказа письмом и в его кабинет; заказ остаётся "
            "черновиком, ответ партнёра вписывает цены в его строки. Не черновик — `ORDER_NOT_DRAFT`, у всех строк "
            "цена — `NOTHING_TO_PRICE`, нет адреса — `SUPPLIER_EMAIL_REQUIRED`."
        ),
        tags=TAGS,
        request=OrderPriceRequestInSerializer,
        responses={201: PriceRequestSerializer, **ERRORS},
    )
    def post(self, request, order_id: int):
        serializer = OrderPriceRequestInSerializer(data=request.data or {})
        if not serializer.is_valid():
            return invalid(serializer)
        data = serializer.validated_data
        try:
            created = price_requests.create_from_order(
                request.user,
                order_id,
                data.get("line_ids"),
                note=data["note"],
                to_email=data["to_email"],
            )
            return Response(price_requests.present(created), status=status.HTTP_201_CREATED)
        except StockError as exc:
            return fail(exc)


class OrderConfirmView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/orders/<id>/confirm/ — поставщик подтвердил (отправлен → подтверждён); нужна ожидаемая дата."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_confirm",
        summary="Отметить подтверждение поставщика",
        description=(
            "Сотрудник записывает подтверждение партнёра («за партнёра», ПАРТНЁР-ЗА-2) — и при открытом Кабинете; `source` — "
            "как партнёр ответил. Подтверждённый заказ с той же датой возвращается как есть."
        ),
        tags=TAGS,
        request=OrderConfirmInSerializer,
        responses={200: OrderDetailSerializer, **ERRORS},
    )
    def post(self, request, order_id: int):
        serializer = OrderConfirmInSerializer(data=request.data or {})
        if not serializer.is_valid():
            return invalid(serializer)
        try:
            order = orders.confirm_order(
                request.user,
                order_id,
                expected_date=serializer.validated_data.get("expected_date"),
                delivery=serializer.validated_data.get("delivery", ""),
                delivery_note=serializer.validated_data.get("delivery_note", ""),
                source=serializer.validated_data.get("source", ""),
                person=serializer.validated_data.get("person", ""),
                occurred_on=serializer.validated_data.get("occurred_on"),
                comment=serializer.validated_data.get("comment", ""),
            )
            return Response(orders.present_detail(request.user, order))
        except StockError as exc:
            return fail(exc)


class OrderExpectedDateView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/orders/<id>/expected-date/ — новая ожидаемая дата отправленного или подтверждённого заказа."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_expected_date",
        summary="Новая ожидаемая дата заказа",
        description=(
            "Заказ отправлен или подтверждён и не получен целиком. Дата — не раньше сегодня; причина обязательна и "
            "пишется в историю заказа («было → стало»), партнёру не уходит и ничего ему не отправляет. Запрос партнёра "
            "на перенос этим решён. Отказы: `ORDER_CLOSED`, `TRANSITION_NOT_ALLOWED` (черновик), `EXPECTED_DATE_PAST`, "
            "`EXPECTED_DATE_UNCHANGED`, `REASON_REQUIRED`."
        ),
        tags=TAGS,
        request=OrderExpectedDateInSerializer,
        responses={200: OrderDetailSerializer, **ERRORS},
    )
    def post(self, request, order_id: int):
        serializer = OrderExpectedDateInSerializer(data=request.data or {})
        if not serializer.is_valid():
            return invalid(serializer)
        try:
            order = orders.change_expected_date(request.user, order_id, **serializer.validated_data)
            return Response(orders.present_detail(request.user, order))
        except StockError as exc:
            return fail(exc)


class OrderShipView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/orders/<id>/ship/ — сотрудник записывает отгрузку партнёра (то же, что уведомление из Кабинета)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_ship",
        summary="Записать отгрузку партнёра",
        description="Накладная, перевозчик, трек, дата отгрузки и источник; действие сотрудника «за партнёра» (ПАРТНЁР-ЗА-2).",
        tags=TAGS,
        request=OrderShipInSerializer,
        responses={200: OrderDetailSerializer, **ERRORS},
    )
    def post(self, request, order_id: int):
        serializer = OrderShipInSerializer(data=request.data or {})
        if not serializer.is_valid():
            return invalid(serializer)
        try:
            order = orders.record_partner_shipment(request.user, order_id, **serializer.validated_data)
            return Response(orders.present_detail(request.user, order))
        except StockError as exc:
            return fail(exc)


class OrderCancelView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/orders/<id>/cancel/ — отменить заказ (если по нему ещё ничего не принято)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_cancel",
        summary="Отменить заказ",
        tags=TAGS,
        request=OrderCancelInSerializer,
        responses={200: OrderDetailSerializer, **ERRORS},
    )
    def post(self, request, order_id: int):
        serializer = OrderCancelInSerializer(data=request.data or {})
        if not serializer.is_valid():
            return invalid(serializer)
        try:
            order = orders.cancel_order(request.user, order_id, reason=serializer.validated_data["reason"])
            return Response(orders.present_detail(request.user, order))
        except StockError as exc:
            return fail(exc)


class OrderReceiptView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/orders/<id>/receipts/ — приёмка по строкам заказа (частичная); остаток склада растёт."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_order_receive",
        summary="Принять товар от поставщика по строкам заказа",
        tags=TAGS,
        request=ReceiptInSerializer,
        responses={200: OrderDetailSerializer, **ERRORS},
    )
    def post(self, request, order_id: int):
        serializer = ReceiptInSerializer(data=request.data)
        if not serializer.is_valid():
            return invalid(serializer)
        data = serializer.validated_data
        try:
            order = orders.receive(
                request.user,
                order_id,
                [
                    orders.ReceiptInput(
                        row["order_line_id"],
                        row["quantity"],
                        row["cell"],
                        tracking=ReceiptTracking(
                            serials=row["serials"],
                            lot=row["lot"],
                            expiry=row["expiry_date"],
                            doc_number=row["doc_number"],
                            doc_valid_until=row["doc_valid_until"],
                        ),
                    )
                    for row in data["lines"]
                ],
                supplier_doc=data["supplier_doc"],
                note=data["note"],
            )
            return Response(orders.present_detail(request.user, order))
        except StockError as exc:
            return fail(exc)


class ReceiptListView(APIView):
    """GET /api/v1/stock/receipts/ — «Приёмка»: ждут товара и последние приёмки."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="stock_receipts_list",
        summary="Приёмка: ожидаемые строки и последние приёмки",
        tags=TAGS,
        responses={200: ReceiptsSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        try:
            return Response(overview.pending_receipts(request.user))
        except StockError as exc:
            return fail(exc)


class OverdueListView(APIView):
    """GET /api/v1/stock/overdue/ — просроченные заказы (источник вида очереди `supplier_overdue`)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="stock_overdue_list",
        summary="Просроченные заказы поставщикам",
        tags=TAGS,
        responses={200: OverdueListSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        try:
            return Response({"results": orders.overdue_orders(request.user)})
        except StockError as exc:
            return fail(exc)


class SupplyTaskListView(APIView):
    """GET /api/v1/stock/tasks/ — дела снабженца: черновики, переносы дат, отгрузки, заявки на партнёрство (план 0.7)."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="stock_tasks_list",
        summary="Дела снабженца",
        tags=TAGS,
        parameters=[
            OpenApiParameter(
                "covering",
                int,
                many=True,
                description="CRM-id сотрудников, которых смотрящий сегодня замещает (BFF берёт их из CRM)",
            ),
            OpenApiParameter(
                "with",
                str,
                enum=["overdue"],
                description="Добавить просроченные заказы (`/stock/overdue/`) тем же запросом",
            ),
        ],
        responses={200: SupplyTaskListSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        try:
            asked = request.query_params.getlist("covering")
            covering = tuple(int(v) for v in asked if v.isdecimal() and len(v) < 19)
            body = {"results": tasks.supply_tasks(request.user, covering)}
        except StockError as exc:
            return fail(exc)
        if request.query_params.get("with") == "overdue":
            try:
                body["overdue"] = orders.overdue_orders(request.user)
            except StockError:
                body["overdue"] = None
        return Response(body)


def _partner_names(data) -> dict:
    return {
        row["line_id"]: {"name": row["name"], "article": row.get("article", "")}
        for row in data.get("partner_names", [])
    }


class PriceRequestPreviewView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/price-requests/preview/ — что увидит партнёр: тема, строки нашими словами, заметка, адрес."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_price_request_preview",
        summary="Предпросмотр запроса цены партнёру (ничего не отправляет)",
        tags=TAGS,
        request=PriceRequestInSerializer,
        responses={200: PriceRequestPreviewSerializer, **ERRORS},
    )
    def post(self, request):
        serializer = PriceRequestInSerializer(data=request.data)
        if not serializer.is_valid():
            return invalid(serializer)
        data = serializer.validated_data
        try:
            return Response(
                price_requests.preview(
                    request.user,
                    data["deal_id"],
                    data["supplier_id"],
                    data["line_ids"],
                    note=data["note"],
                    to_email=data["to_email"],
                    partner_names=_partner_names(data),
                )
            )
        except StockError as exc:
            return fail(exc)


class PriceRequestListView(RoleGatedViewMixin, APIView):
    """GET/POST /api/v1/stock/price-requests/ — журнал запросов цены; POST — запросить цену у поставщика письмом."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_price_requests_list",
        summary="Журнал запросов цены у поставщиков",
        tags=TAGS,
        parameters=[
            OpenApiParameter("deal_id", int),
            OpenApiParameter("supplier_id", int),
            OpenApiParameter("supplier_order_id", int),
        ],
        responses={200: PriceRequestListSerializer, 403: ERRORS[403]},
    )
    def get(self, request):
        try:
            return Response(
                {
                    "results": price_requests.list_requests(
                        request.user,
                        deal_id=_int(request.query_params.get("deal_id")),
                        supplier_id=_int(request.query_params.get("supplier_id")),
                        supplier_order_id=_int(request.query_params.get("supplier_order_id")),
                    )
                }
            )
        except StockError as exc:
            return fail(exc)

    @extend_schema(
        operation_id="stock_price_request_create",
        summary="Запросить цену у поставщика (письмо) по строкам расчёта",
        tags=TAGS,
        request=PriceRequestInSerializer,
        responses={201: PriceRequestSerializer, **ERRORS},
    )
    def post(self, request):
        serializer = PriceRequestInSerializer(data=request.data)
        if not serializer.is_valid():
            return invalid(serializer)
        data = serializer.validated_data
        try:
            created = price_requests.create(
                request.user,
                data["deal_id"],
                data["supplier_id"],
                data["line_ids"],
                note=data["note"],
                to_email=data["to_email"],
                partner_names=_partner_names(data),
            )
            created = PriceRequest.objects.select_related("supplier", "deal", "requested_by", "answered_by").get(
                pk=created.pk
            )
            return Response(price_requests.present(created), status=status.HTTP_201_CREATED)
        except StockError as exc:
            return fail(exc)


class PriceRequestAnswerView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/price-requests/<id>/answer/ — отметить, что поставщик ответил (цена внесена в расчёт)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_price_request_answer",
        summary="Отметить ответ поставщика",
        tags=TAGS,
        request=PriceRequestAnswerInSerializer,
        responses={200: PriceRequestSerializer, **ERRORS},
    )
    def post(self, request, request_id: int):
        serializer = PriceRequestAnswerInSerializer(data=request.data or {})
        if not serializer.is_valid():
            return invalid(serializer)
        try:
            answered = price_requests.mark_answered(request.user, request_id, serializer.validated_data["note"])
            answered = PriceRequest.objects.select_related("supplier", "deal", "requested_by", "answered_by").get(
                pk=answered.pk
            )
            return Response(price_requests.present(answered))
        except StockError as exc:
            return fail(exc)


class PriceRequestAnswerOnBehalfView(RoleGatedViewMixin, APIView):
    """POST /api/v1/stock/price-requests/<id>/answer-on-behalf/ — сотрудник вносит ответ партнёра (ПАРТНЁР-ЗА-1)."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}

    @extend_schema(
        operation_id="stock_price_request_answer_on_behalf",
        summary="Внести ответ партнёра на запрос цены",
        tags=TAGS,
        request=PriceRequestAnswerOnBehalfInSerializer,
        responses={200: PriceRequestSerializer, **ERRORS},
    )
    def post(self, request, request_id: int):
        serializer = PriceRequestAnswerOnBehalfInSerializer(data=request.data)
        if not serializer.is_valid():
            return invalid(serializer)
        data = serializer.validated_data
        try:
            price_requests.answer_on_behalf(
                request.user,
                request_id,
                lines=[dict(row) for row in data["lines"]],
                note=data["note"],
                currency=data.get("currency"),
                valid_until=data.get("valid_until"),
                channel=data["channel"],
                from_name=data["from_name"],
                occurred_on=data["occurred_on"],
            )
            return Response(price_requests.reload(request_id, request.user))
        except StockError as exc:
            return fail(exc)


# ── ДК-5: ссылки партнёра на запрос цены и заказ — список и «Отозвать ссылку» ─────────────────────────────────────────


def _partner_links(kind: str, doc) -> dict:
    from portal.services.doc_links import document_link_rows, new_link_possible

    links = document_link_rows(kind, doc)
    return {
        "links": links,
        "can_revoke": any(row["state"] == "active" for row in links),
        "new_link_possible": new_link_possible(kind, doc),
    }


def _load_partner_document(kind: str, pk: int):
    from inventory.access import StockError

    if kind == "supplier_order":
        # без `orders._order_or_404`: он умеет блокировать строку, а чтение ссылок блокировок не берёт
        found = SupplierOrder.objects.select_related("supplier", "currency").filter(pk=pk).first()
        if found is None:
            raise StockError("ORDER_NOT_FOUND", 404)
        return found
    found = PriceRequest.objects.select_related("supplier", "deal").filter(pk=pk).first()
    if found is None:
        raise StockError("REQUEST_NOT_FOUND", 404)
    return found


class _PartnerLinksView(RoleGatedViewMixin, APIView):
    """Ссылки партнёра на документ; право — то же, что на его отправку (`supply.manage`), в том числе на чтение списка."""

    permission_classes = [IsAuthenticated]
    required_permissions = {"POST": "supply.manage"}
    document_kind: str
    id_kwarg: str

    def _document(self, request, **kwargs):
        from inventory.access import require_supply

        require_supply(request.user)
        return _load_partner_document(self.document_kind, kwargs[self.id_kwarg])


class OrderPartnerLinksView(_PartnerLinksView):
    """GET /api/v1/stock/orders/<id>/partner-links/ — ссылки партнёра на заказ: кому, когда, открыта ли, состояние."""

    document_kind = "supplier_order"
    id_kwarg = "order_id"

    @extend_schema(
        operation_id="stock_order_partner_links",
        summary="Ссылки партнёра на заказ в Кабинете",
        description="Каждая личная ссылка, с которой заказ ушёл партнёру: адрес замаскирован, отправлена, открыта, "
        "состояние (`active`, `revoked`, `expired`). Ссылки других документов не попадают.",
        tags=TAGS,
        responses={200: DocumentClientLinksSerializer, **READ_ERRORS},
    )
    def get(self, request, order_id: int):
        try:
            return Response(_partner_links(self.document_kind, self._document(request, order_id=order_id)))
        except StockError as exc:
            return fail(exc)


class OrderRevokePartnerLinksView(_PartnerLinksView):
    """POST /api/v1/stock/orders/<id>/revoke-partner-links/ — отозвать все живые ссылки заказа."""

    document_kind = "supplier_order"
    id_kwarg = "order_id"

    @extend_schema(
        operation_id="stock_order_revoke_partner_links",
        summary="Отозвать ссылки партнёра на заказ",
        description="Гасит каждую живую ссылку ЭТОГО заказа (у всех контактов); повтор ничего не меняет. Дальнейшее "
        "открытие — 410 `DOC_LINK_REVOKED`. В ответе — обновлённый список.",
        tags=TAGS,
        request=None,
        responses={200: DocumentClientLinksSerializer, **READ_ERRORS},
    )
    def post(self, request, order_id: int):
        from portal.services.doc_links import revoke_document_links_logged

        try:
            doc = self._document(request, order_id=order_id)
        except StockError as exc:
            return fail(exc)
        revoke_document_links_logged(self.document_kind, doc, request.user)
        return Response(_partner_links(self.document_kind, doc))


class PriceRequestPartnerLinksView(_PartnerLinksView):
    """GET /api/v1/stock/price-requests/<id>/partner-links/ — ссылки партнёра на запрос цены."""

    document_kind = "price_request"
    id_kwarg = "request_id"

    @extend_schema(
        operation_id="stock_price_request_partner_links",
        summary="Ссылки партнёра на запрос цены в Кабинете",
        description="Каждая личная ссылка, с которой запрос ушёл партнёру: адрес замаскирован, отправлена, открыта, "
        "состояние (`active`, `revoked`, `expired`). Ссылки других документов не попадают.",
        tags=TAGS,
        responses={200: DocumentClientLinksSerializer, **READ_ERRORS},
    )
    def get(self, request, request_id: int):
        try:
            return Response(_partner_links(self.document_kind, self._document(request, request_id=request_id)))
        except StockError as exc:
            return fail(exc)


class PriceRequestRevokePartnerLinksView(_PartnerLinksView):
    """POST /api/v1/stock/price-requests/<id>/revoke-partner-links/ — отозвать все живые ссылки запроса."""

    document_kind = "price_request"
    id_kwarg = "request_id"

    @extend_schema(
        operation_id="stock_price_request_revoke_partner_links",
        summary="Отозвать ссылки партнёра на запрос цены",
        description="Гасит каждую живую ссылку ЭТОГО запроса (у всех контактов); повтор ничего не меняет. В ответе — "
        "обновлённый список.",
        tags=TAGS,
        request=None,
        responses={200: DocumentClientLinksSerializer, **READ_ERRORS},
    )
    def post(self, request, request_id: int):
        from portal.services.doc_links import revoke_document_links_logged

        try:
            doc = self._document(request, request_id=request_id)
        except StockError as exc:
            return fail(exc)
        revoke_document_links_logged(self.document_kind, doc, request.user)
        return Response(_partner_links(self.document_kind, doc))
