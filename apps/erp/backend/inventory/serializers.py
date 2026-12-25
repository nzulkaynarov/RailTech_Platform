"""Схемы запросов и ответов «Склада» (D2-2, `inventory.views`): остатки, резервы, отгрузки, выбор поставщика.
Ответы собирают `inventory.services.overview` и `inventory.services.stock` словарями; сериализаторы — их явная схема для
OpenAPI (`/api/v1/stock/*`) и проверка тел запросов."""

from decimal import Decimal

from rest_framework import serializers

from catalog.constants import TrackingClass
from catalog.item_ref import ItemRefSerializer
from core.person_ref import PersonRefSerializer
from core.quantity import QuantityField
from crm.serializers.client_receives import ClientReceivesSerializer
from crm.serializers.projects import RefusalPersonSerializer

RESERVATION_STATUSES = ("active", "released", "fulfilled")
#: Учёт единиц категории (ADR-0021): серийный, партия, только количество.
TRACKING_CLASSES = TrackingClass.choices
TRACE_KINDS = ("serial", "lot")
TRACE_STATUSES = ("in_stock", "shipped")
ORDER_STATUSES = ("draft", "sent", "confirmed", "received", "cancelled")


class StockDealRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField(allow_null=True, help_text="Номер заявки или проекта (`Deal.number`)")
    client_name = serializers.CharField(allow_null=True)
    stage_code = serializers.CharField(
        allow_null=True, help_text="Стадия сделки (`DealStage.code`): вид — заявка или проект — по ней, не по номеру"
    )


class StockRightsSerializer(serializers.Serializer):
    manage = serializers.BooleanField(help_text="Резервы, корректировки, заказы поставщикам, приёмка (`supply.manage`)")
    ship = serializers.BooleanField(help_text="Отгрузки по проектам (`fulfillment.manage`)")


class StockCellSerializer(serializers.Serializer):
    cell = serializers.CharField(allow_null=True, help_text="Пусто — товар лежит без ячейки")
    on_hand = QuantityField()


class StockRowSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    item = ItemRefSerializer(help_text="Позиция каталога (ЕД-4)")
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)
    unit = serializers.CharField(allow_blank=True)
    on_hand = QuantityField()
    reserved = QuantityField(help_text="Остаток резервов действующих проектов")
    free = QuantityField(help_text="Свободный остаток: остаток − резервы")
    incoming = serializers.IntegerField(help_text="Ожидается по отправленным и подтверждённым заказам поставщикам")
    next_expected = serializers.DateField(allow_null=True)
    cells = StockCellSerializer(many=True)


class StockBalanceListSerializer(serializers.Serializer):
    results = StockRowSerializer(many=True)
    rights = StockRightsSerializer()


class StockTraceUnitShortSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=TRACE_KINDS)
    number = serializers.CharField(help_text="Серийный номер или номер партии изготовителя")
    expiry_date = serializers.DateField(allow_null=True, help_text="Годен до (партия)")
    available = serializers.IntegerField(help_text="Сколько ещё на складе: серийный — 1, партия — остаток партии")


class StockReservationSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    product_name = serializers.CharField()
    item = ItemRefSerializer(help_text="Позиция каталога (ЕД-4)")
    deal = StockDealRefSerializer()
    quote_item_id = serializers.IntegerField(allow_null=True)
    quantity = QuantityField()
    shipped_quantity = QuantityField()
    remaining = serializers.IntegerField()
    status = serializers.ChoiceField(choices=RESERVATION_STATUSES)
    created_at = serializers.DateTimeField()
    created_by_name = serializers.CharField(allow_null=True)
    created_by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    tracking = serializers.ChoiceField(choices=TRACKING_CLASSES, help_text="Учёт единиц товара по его категории")
    units = StockTraceUnitShortSerializer(
        many=True, help_text="Свободные серийные или партии товара — выбор при отгрузке (S/L); у N пусто"
    )


class StockShipBlockedSerializer(serializers.Serializer):
    reason = serializers.ChoiceField(
        choices=["contract", "invoice"], help_text="Договор не подписан или счёт не выставлен"
    )
    who_can = RefusalPersonSerializer(many=True, help_text="Кто отмечает договор подписанным или выставляет счёт")
    project = serializers.CharField(allow_null=True, help_text="Номер проекта; заявка ещё не проект — нет")


class StockReservationListSerializer(serializers.Serializer):
    results = StockReservationSerializer(many=True)
    ship_blocked = StockShipBlockedSerializer(
        required=False,
        allow_null=True,
        help_text="С `deal_id`: отгружать рано — почему и кто это снимет; нет — можно",
    )
    client_receives = ClientReceivesSerializer(
        required=False,
        allow_null=True,
        help_text="С `deal_id`: что получит клиент, когда отгрузкой уйдёт весь товар (OUT-C2); иначе — нет",
    )


class StockIncomingOrderSerializer(serializers.Serializer):
    order_id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=ORDER_STATUSES)
    supplier_name = serializers.CharField()
    expected_date = serializers.DateField(allow_null=True)
    quantity_left = QuantityField()


class StockMovementSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=("receipt", "shipment", "adjustment"))
    quantity = QuantityField(help_text="Плюс — приход, минус — расход")
    cell = serializers.CharField(allow_null=True)
    at = serializers.DateTimeField()
    by_name = serializers.CharField(allow_null=True)
    by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    note = serializers.CharField(allow_null=True)


class StockProductSerializer(StockRowSerializer):
    reservations = StockReservationSerializer(many=True)
    incoming_orders = StockIncomingOrderSerializer(many=True)
    movements = StockMovementSerializer(many=True)
    rights = StockRightsSerializer()


class StockShipmentUnitSerializer(serializers.Serializer):
    number = serializers.CharField()
    quantity = QuantityField()


class StockShipmentLineSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    item = ItemRefSerializer(help_text="Позиция каталога (ЕД-4)")
    name = serializers.CharField()
    quantity = QuantityField()
    cell = serializers.CharField(allow_null=True)
    units = StockShipmentUnitSerializer(many=True, help_text="Серийные или партии, ушедшие этой строкой")


class StockShipmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField(help_text="Номер внутренней накладной (SHP-2026-001)")
    deal = StockDealRefSerializer()
    tracking = serializers.CharField(allow_null=True)
    carrier = serializers.CharField(allow_null=True)
    note = serializers.CharField(allow_null=True)
    shipped_at = serializers.DateTimeField()
    shipped_by_name = serializers.CharField(allow_null=True)
    shipped_by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    lines = StockShipmentLineSerializer(many=True)


class StockShipmentListSerializer(serializers.Serializer):
    results = StockShipmentSerializer(many=True)
    rights = StockRightsSerializer()


class StockSupplierSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    inn = serializers.CharField(allow_null=True)
    email = serializers.CharField(allow_null=True, help_text="Адрес для писем: почта компании или основного контакта")


class StockSupplierListSerializer(serializers.Serializer):
    results = StockSupplierSerializer(many=True)


class StockOrderRefSerializer(serializers.Serializer):
    number = serializers.CharField()
    status = serializers.CharField(help_text="`draft`, `sent`, `confirmed`")


class StockErrorSerializer(serializers.Serializer):
    detail = serializers.CharField(help_text="Код отказа (`UPPER_SNAKE`)")
    who_can = RefusalPersonSerializer(
        many=True,
        required=False,
        help_text="WAY-1b: кто может это действие (держатели права; права не держит никто — те, кто может его назначить)",
    )
    fields = serializers.DictField(
        required=False,
        help_text="`VALIDATION_FAILED`: ошибки полей тела запроса — поле → список кодов или вложенные ошибки",
    )
    orders = StockOrderRefSerializer(
        many=True,
        required=False,
        help_text="`NO_SHORTAGE`: живые заказы, по которым идёт товар этой заявки",
    )
    free = QuantityField(required=False, help_text="`NOT_ENOUGH_STOCK`: сколько можно взять")
    max = serializers.IntegerField(
        required=False, help_text="`QUANTITY_OUT_OF_RANGE`: наибольшее допустимое количество"
    )
    reserved = QuantityField(required=False, help_text="`BELOW_RESERVED`: сколько в резервах")
    on_hand = QuantityField(required=False)
    shipped = serializers.IntegerField(required=False, help_text="`BELOW_SHIPPED`: уже отгружено")
    missing_prices = serializers.IntegerField(required=False, help_text="`ORDER_INCOMPLETE`: строк без цены")
    missing_date = serializers.BooleanField(required=False, help_text="`ORDER_INCOMPLETE`: нет ожидаемой даты")
    current = serializers.CharField(
        required=False, help_text="`TRANSITION_NOT_ALLOWED`, `ORDER_NOT_CONFIRMED`: текущий статус"
    )
    target = serializers.CharField(required=False, help_text="`TRANSITION_NOT_ALLOWED`: куда хотели перейти")
    expected = serializers.IntegerField(
        required=False, help_text="`SERIALS_REQUIRED`, `SERIALS_COUNT_MISMATCH`, `UNITS_*`: сколько номеров нужно"
    )
    given = serializers.IntegerField(required=False, help_text="`*_COUNT_MISMATCH`: сколько передано")
    number = serializers.CharField(
        required=False, help_text="`SERIAL_DUPLICATE`, `SERIAL_EXISTS`, `UNIT_NOT_AVAILABLE`: номер, о котором речь"
    )


# ── запросы ────────────────────────────────────────────────────────────────────────────────────────────────────────


class StockAdjustInSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(min_value=1)
    quantity = QuantityField(help_text="Плюс — оприходовать, минус — списать; не ноль")
    cell = serializers.CharField(required=False, allow_blank=True, max_length=32, default="")
    note = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")

    def validate_quantity(self, value):
        if value == 0:
            raise serializers.ValidationError("QUANTITY_REQUIRED")
        return value


class StockReserveInSerializer(serializers.Serializer):
    deal_id = serializers.IntegerField(min_value=1)
    quote_item_id = serializers.IntegerField(min_value=1)
    quantity = QuantityField(min_value=Decimal("0.001"))


class StockShipUnitInSerializer(serializers.Serializer):
    unit_id = serializers.IntegerField(min_value=1)
    quantity = QuantityField(min_value=Decimal("0.001"), required=False, default=1, help_text="Серийный — 1")


class StockShipLineInSerializer(serializers.Serializer):
    reservation_id = serializers.IntegerField(min_value=1)
    quantity = QuantityField(min_value=Decimal("0.001"))
    units = StockShipUnitInSerializer(
        many=True, required=False, default=list, max_length=1000, help_text="Обязательно для товаров S/L (ADR-0021)"
    )


class StockShipInSerializer(serializers.Serializer):
    deal_id = serializers.IntegerField(min_value=1)
    lines = StockShipLineInSerializer(many=True, allow_empty=False, max_length=100)
    tracking = serializers.CharField(required=False, allow_blank=True, max_length=128, default="")
    carrier = serializers.CharField(required=False, allow_blank=True, max_length=128, default="")
    note = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


# ── прослеживаемость (ADR-0021) ────────────────────────────────────────────────────────────────────────────────────


class StockTraceProductSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    item = ItemRefSerializer(help_text="Позиция каталога (ЕД-4)")
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)


class StockTraceOriginSerializer(serializers.Serializer):
    receipt_id = serializers.IntegerField()
    received_at = serializers.DateTimeField()
    supplier_doc = serializers.CharField(allow_null=True)
    order_id = serializers.IntegerField()
    order_number = serializers.CharField()
    supplier_name = serializers.CharField()
    manufacturer = serializers.CharField(allow_null=True)
    doc_number = serializers.CharField(allow_null=True, help_text="№ сертификата или декларации на приёмке")
    doc_valid_until = serializers.DateField(allow_null=True)
    deal = StockDealRefSerializer(allow_null=True, help_text="Проект, под который заказывали")


class StockTraceDestinationSerializer(serializers.Serializer):
    shipment_id = serializers.IntegerField()
    shipment_number = serializers.CharField()
    shipped_at = serializers.DateTimeField()
    quantity = QuantityField()
    deal = StockDealRefSerializer()


class StockTraceUnitSerializer(StockTraceUnitShortSerializer):
    quantity = QuantityField()
    shipped_quantity = QuantityField()
    status = serializers.ChoiceField(choices=TRACE_STATUSES)
    product = StockTraceProductSerializer()
    origin = StockTraceOriginSerializer(help_text="Откуда: приёмка, заказ, поставщик, изготовитель, документ")
    destinations = StockTraceDestinationSerializer(many=True, help_text="Куда: отгрузки, клиент, проект")


class StockTraceListSerializer(serializers.Serializer):
    results = StockTraceUnitSerializer(many=True)
