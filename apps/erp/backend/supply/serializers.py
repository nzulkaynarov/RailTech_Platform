"""Схемы запросов и ответов «Закупок» (D2-2, `supply.views`): заказы поставщикам, приёмка, запросы цен, просрочка.
Ответы собирают `supply.services` и `inventory.services.overview` словарями; сериализаторы — их явная схема для OpenAPI
(`/api/v1/stock/*`) и проверка тел запросов."""

from decimal import Decimal

from inventory.serializers import TRACKING_CLASSES, StockDealRefSerializer, StockRightsSerializer
from rest_framework import serializers

from catalog.item_ref import ItemRefSerializer
from core.person_ref import PersonRefSerializer
from core.quantity import QuantityField
from crm.serializers.client_receives import ClientReceivesSerializer

ORDER_STATUSES = ("draft", "sent", "confirmed", "received", "cancelled")
RECEIPT_STATES = ("none", "partial", "full")
LOG_KINDS = ("created", "edited", "sent", "confirmed", "receipt", "received", "cancelled", "overdue")


class OrderRightsSerializer(StockRightsSerializer):
    prices = serializers.BooleanField(help_text="Видит цены поставщиков (`quote.view_cost_margin` или зона товаров)")


class OrderSupplierSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    email = serializers.CharField(required=False, allow_null=True, help_text="Только в карточке заказа")


class OrderActionsSerializer(serializers.Serializer):
    edit = serializers.BooleanField()
    send = serializers.BooleanField(help_text="Черновик полный: у всех строк цена и есть ожидаемая дата (СЦ-10)")
    request_price = serializers.BooleanField(
        help_text="Черновик с строками без цены: «Запросить цену» у партнёра (СЦ-10)"
    )
    resend = serializers.BooleanField(
        required=False,
        help_text="Заказ отправлен, но письмо партнёру не ушло: «Отправить ещё раз» — тот же POST …/send/ (Б-5)",
    )
    confirm = serializers.BooleanField()
    ship = serializers.BooleanField(help_text="ПАРТНЁР-ЗА-2: подтверждённый заказ — записать отгрузку партнёра")
    receive = serializers.BooleanField()
    reschedule = serializers.BooleanField(
        help_text="ORDER-DATE-1: отправленный или подтверждённый заказ — назначить новую ожидаемую дату (POST …/expected-date/)"
    )
    cancel = serializers.BooleanField()


class OrderRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField(help_text="Номер заказа поставщику (PO-2026-001)")
    status = serializers.ChoiceField(choices=ORDER_STATUSES)
    mail_state = serializers.ChoiceField(
        choices=["queued", "sent", "failed"],
        allow_null=True,
        help_text="СНАБ-1: итог письма партнёру отправленного заказа; черновик и прочие статусы — null",
    )
    supplier = OrderSupplierSerializer(
        allow_null=True,
        help_text="Черновик «Поставщик не выбран» (строки без предложения партнёра при принятии КП) — null",
    )
    expected_date = serializers.DateField(allow_null=True)
    overdue = serializers.BooleanField(
        help_text="Ожидаемая дата прошла, заказ отправлен или подтверждён, но не получен"
    )
    days_overdue = serializers.IntegerField(allow_null=True)
    currency = serializers.CharField(allow_null=True)
    lines_count = serializers.IntegerField()
    quantity = QuantityField()
    received_quantity = QuantityField()
    receipt_state = serializers.ChoiceField(choices=RECEIPT_STATES)
    total = serializers.DecimalField(
        max_digits=16,
        decimal_places=2,
        allow_null=True,
        help_text="Сумма заказа — только с правом видеть цены поставщиков",
    )
    projects = StockDealRefSerializer(many=True)
    created_at = serializers.DateTimeField()
    created_by_name = serializers.CharField(allow_null=True)
    created_by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    actions = OrderActionsSerializer()


class OrderListSerializer(serializers.Serializer):
    results = OrderRowSerializer(many=True)
    rights = OrderRightsSerializer()


class OrderLineOfferSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    incoterms = serializers.CharField(allow_null=True, help_text="Базис поставки цены поставщика")
    valid_until = serializers.DateField(allow_null=True, help_text="Цена действует до")
    expired = serializers.BooleanField()


class OrderLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    position = serializers.IntegerField()
    product_id = serializers.IntegerField(allow_null=True)
    item = ItemRefSerializer(allow_null=True, help_text="Позиция каталога (ЕД-4); null — строка без карточки")
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)
    needs_partner_name = serializers.BooleanField(
        help_text="Название строки — слова клиента: чтобы отправить заказ, его надо назвать для партнёра (name — подсказка)"
    )
    unit = serializers.CharField(allow_blank=True)
    quantity = QuantityField()
    received_quantity = QuantityField()
    unit_price = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    line_total = serializers.DecimalField(max_digits=16, decimal_places=2, allow_null=True)
    deal = StockDealRefSerializer(allow_null=True)
    quote_item_id = serializers.IntegerField(allow_null=True)
    offer = OrderLineOfferSerializer(allow_null=True, help_text="Цена поставщика, из которой создана строка")
    price_from_calc = serializers.BooleanField(
        help_text="Цена строки — закупка из расчёта проекта (а не цена партнёра из каталога и не введённая в заказе)"
    )
    tracking = serializers.ChoiceField(choices=TRACKING_CLASSES, help_text="Учёт единиц товара по категории")
    requires_doc = serializers.BooleanField(help_text="Категория требует документ соответствия на приёмке")


class DoneReceiptLineSerializer(serializers.Serializer):
    name = serializers.CharField()
    item = ItemRefSerializer(allow_null=True, help_text="Позиция каталога (ЕД-4); null — строка без карточки")
    quantity = QuantityField()
    unit = serializers.CharField(allow_blank=True, help_text="Единица строки заказа")
    cell = serializers.CharField(allow_null=True)
    units = serializers.ListField(child=serializers.CharField(), help_text="Принятые серийные или номер партии")
    expiry_date = serializers.DateField(allow_null=True)
    doc_number = serializers.CharField(allow_null=True)
    doc_valid_until = serializers.DateField(allow_null=True)


class ReceiptLineSerializer(DoneReceiptLineSerializer):
    order_line_id = serializers.IntegerField()


class OrderReceiptSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    received_at = serializers.DateTimeField()
    received_by_name = serializers.CharField(allow_null=True)
    received_by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    supplier_doc = serializers.CharField(allow_null=True)
    note = serializers.CharField(allow_null=True)
    lines = ReceiptLineSerializer(many=True)


class OrderLogSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=LOG_KINDS)
    at = serializers.DateTimeField()
    by_name = serializers.CharField(allow_null=True)
    by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    detail = serializers.CharField(allow_null=True)


class OrderShipmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    supplier_doc = serializers.CharField()
    carrier = serializers.CharField(allow_null=True)
    tracking_number = serializers.CharField(allow_null=True)
    shipped_on = serializers.DateField(allow_null=True)
    source = serializers.CharField(
        help_text="`cabinet` — партнёр сам; иначе канал `OnBehalfChannel`: `phone`, `email`, `messenger`, `in_person`, `paper`"
    )
    source_person = serializers.CharField(allow_null=True, help_text="Кто у партнёра сообщил; из Кабинета — null")
    occurred_on = serializers.DateField(allow_null=True, help_text="Когда партнёр сообщил; из Кабинета — null")
    comment = serializers.CharField(
        allow_null=True, help_text="Внутренний комментарий сотрудника; партнёру не отдаётся"
    )
    recorded_by = PersonRefSerializer(
        allow_null=True, help_text="Сотрудник, записавший за партнёра; из Кабинета — null"
    )
    at = serializers.DateTimeField()


class OrderMailSerializer(serializers.Serializer):
    """Итог письма партнёру (0.10, FR-12): в очереди почтового сервиса, отправлено или не отправлено с кодом причины."""

    state = serializers.ChoiceField(choices=["queued", "sent", "failed"])
    reason = serializers.CharField(
        allow_null=True, help_text="Код причины неудачи: smtp_not_configured, rejected, auth_failed, unavailable…"
    )


class OrderSendMissingSerializer(serializers.Serializer):
    prices = serializers.IntegerField(help_text="Сколько строк без цены")
    date = serializers.BooleanField(help_text="Нет ожидаемой даты")


class OrderPriceRequestStateSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    requested_at = serializers.DateTimeField()
    status = serializers.ChoiceField(choices=("sent", "failed"))
    reason = serializers.CharField(
        allow_null=True, help_text="Код причины при `failed`: smtp_not_configured, rejected…; иначе null"
    )
    answered_at = serializers.DateTimeField(allow_null=True)


class OrderShipPersonSerializer(serializers.Serializer):
    name = serializers.CharField()
    position = serializers.CharField(allow_null=True)
    assign = serializers.BooleanField(
        required=False, help_text="Права не держит никто: человек может его назначить, а не выставляет сам"
    )


class OrderReservedPartSerializer(serializers.Serializer):
    """WAY-ACCEPT-2: в резерве только часть товара проекта — сколько из скольки."""

    reserved = serializers.CharField(help_text="Сколько в резерве")
    total = serializers.CharField(help_text="Сколько ещё не отгружено")
    unit = serializers.CharField(
        allow_blank=True, help_text="Единица; пусто — единицы разные, числа считают позиции, удержанные целиком"
    )


class OrderReadyToShipSerializer(serializers.Serializer):
    """WAY-3: проект принятого заказа, товар которого лежит в резерве и ждёт отгрузки."""

    number = serializers.CharField(help_text="Номер проекта")
    wait = serializers.ChoiceField(
        choices=["invoice", "shipment"], help_text="`shipment` — пора отгружать; `invoice` — сначала выставить счёт"
    )
    can_ship = serializers.BooleanField(help_text="Читающий может отгрузить (право `fulfillment.manage`)")
    who = OrderShipPersonSerializer(
        many=True, help_text="`shipment` — кому идёт задача «Отгрузить товар»; `invoice` — кто выставляет счёт"
    )
    part = OrderReservedPartSerializer(required=False, help_text="Нет поля — в резерве весь товар")


class OrderAwaitingContractSerializer(serializers.Serializer):
    """WAY-ACCEPT-1: товар проекта принят и в резерве, но договор не подписан — отгружать ещё нельзя."""

    number = serializers.CharField(help_text="Номер проекта или заявки")
    is_project = serializers.BooleanField(help_text="Нет — клиент ещё не принял КП: это заявка, проекта нет")
    can_ship = serializers.BooleanField(help_text="Читающий может отгрузить после подписи (`fulfillment.manage`)")
    who = OrderShipPersonSerializer(many=True, help_text="Кто отмечает договор подписанным; у заявки — пусто")
    part = OrderReservedPartSerializer(required=False, help_text="Нет поля — в резерве весь товар")


class OrderDetailSerializer(OrderRowSerializer):
    note = serializers.CharField(allow_blank=True, help_text="Внутреннее примечание: партнёру не уходит")
    partner_note = serializers.CharField(
        allow_blank=True, help_text="Комментарий партнёру: в письме с заказом и в кабинете"
    )
    send_missing = OrderSendMissingSerializer(
        allow_null=True,
        help_text="СЦ-10: чего не хватает черновику для отправки партнёру; полный или не черновик — null",
    )
    price_request = OrderPriceRequestStateSerializer(
        allow_null=True, help_text="СЦ-10: последний запрос цены из этого черновика; не было — null"
    )
    sent_at = serializers.DateTimeField(allow_null=True)
    sent_to = serializers.CharField(allow_null=True)
    mail = OrderMailSerializer(allow_null=True)
    handed_manually = serializers.BooleanField(
        help_text="ЗАКАЗ-2: письмо не ушло, партнёр получил заказ иначе — подтверждено как «передан вручную»"
    )
    handed_note = serializers.CharField(
        allow_null=True, help_text="ЗАКАЗ-2: заметка к «передан вручную» («по телефону»)"
    )
    confirmed_at = serializers.DateTimeField(allow_null=True)
    confirm_source = serializers.CharField(
        allow_null=True, help_text="Как партнёр подтвердил: `cabinet` — сам в Кабинете; иначе канал `OnBehalfChannel`"
    )
    confirm_person = serializers.CharField(allow_null=True, help_text="Кто у партнёра подтвердил; из Кабинета — null")
    confirm_occurred_on = serializers.DateField(
        allow_null=True, help_text="Когда партнёр подтвердил (дата события; `confirmed_at` — время записи)"
    )
    confirm_comment = serializers.CharField(
        allow_null=True, help_text="Внутренний комментарий сотрудника; партнёру не отдаётся"
    )
    confirmed_by = PersonRefSerializer(
        allow_null=True, help_text="Сотрудник, записавший подтверждение; из Кабинета — null"
    )
    shipments = OrderShipmentSerializer(many=True, help_text="Отгрузки партнёра: накладные, перевозчик, трек, источник")
    ready_to_ship = OrderReadyToShipSerializer(many=True, help_text="WAY-3: проекты, товар которых ждёт отгрузки")
    awaiting_contract = OrderAwaitingContractSerializer(
        many=True, required=False, help_text="Проекты и заявки, отгрузка которых ждёт подписи договора"
    )
    received_at = serializers.DateTimeField(allow_null=True)
    cancelled_at = serializers.DateTimeField(allow_null=True)
    cancel_reason = serializers.CharField(allow_null=True)
    lines = OrderLineSerializer(many=True)
    receipts = OrderReceiptSerializer(many=True)
    log = OrderLogSerializer(many=True)
    rights = OrderRightsSerializer()
    client_receives = ClientReceivesSerializer(
        allow_null=True, required=False, help_text="Что увидит партнёр после «Принять товар»; `null` — ничего"
    )


class PendingReceiptLineSerializer(serializers.Serializer):
    order_id = serializers.IntegerField()
    order_number = serializers.CharField()
    supplier_name = serializers.CharField()
    expected_date = serializers.DateField(allow_null=True)
    overdue = serializers.BooleanField()
    order_line_id = serializers.IntegerField()
    name = serializers.CharField()
    item = ItemRefSerializer(allow_null=True, help_text="Позиция каталога (ЕД-4); null — строка без карточки")
    article = serializers.CharField(allow_blank=True)
    unit = serializers.CharField(allow_blank=True)
    quantity = QuantityField()
    received_quantity = QuantityField()
    deal = StockDealRefSerializer(allow_null=True)
    tracking = serializers.ChoiceField(choices=TRACKING_CLASSES)
    requires_doc = serializers.BooleanField()


class DoneReceiptSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    order_id = serializers.IntegerField()
    order_number = serializers.CharField()
    supplier_name = serializers.CharField()
    received_at = serializers.DateTimeField()
    received_by_name = serializers.CharField(allow_null=True)
    received_by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    supplier_doc = serializers.CharField(allow_null=True)
    quantity = QuantityField()
    lines = DoneReceiptLineSerializer(many=True)


class ReceiptsSerializer(serializers.Serializer):
    pending = PendingReceiptLineSerializer(many=True)
    done = DoneReceiptSerializer(many=True)
    rights = StockRightsSerializer()


class PriceRequestLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    answer_price = serializers.CharField(
        allow_null=True, help_text="Цена ответа; без права видеть цены поставщиков — null"
    )
    answer_lead_days = serializers.IntegerField(allow_null=True)
    answer_availability = serializers.ChoiceField(choices=("in_stock", "to_order", "out"), allow_null=True)
    answer_analogue = serializers.CharField(allow_null=True)
    answer_no_offer = serializers.BooleanField()
    quote_item_id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)
    quantity = QuantityField()
    unit = serializers.CharField(allow_blank=True)


class PriceRequestAnswerSourceSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=("email", "phone", "messenger", "paper"))
    from_name = serializers.CharField()
    occurred_on = serializers.DateField(allow_null=True)
    recorded_by = PersonRefSerializer(allow_null=True)
    recorded_by_name = serializers.CharField(allow_null=True)


class PriceRequestSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    supplier = OrderSupplierSerializer()
    deal_id = serializers.IntegerField(allow_null=True)
    deal_number = serializers.CharField(allow_null=True)
    supplier_order_id = serializers.IntegerField(
        allow_null=True, help_text="Черновик заказа, из которого запрос (СЦ-10)"
    )
    supplier_order_number = serializers.CharField(allow_null=True)
    requested_at = serializers.DateTimeField()
    requested_by_name = serializers.CharField(allow_null=True)
    requested_by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    to_email = serializers.CharField()
    subject = serializers.CharField()
    note = serializers.CharField(allow_null=True)
    status = serializers.ChoiceField(choices=("sent", "failed"))
    error = serializers.CharField(allow_null=True)
    answered_at = serializers.DateTimeField(allow_null=True)
    answered_by_name = serializers.CharField(allow_null=True)
    answered_by = PersonRefSerializer(allow_null=True, help_text="Сотрудник со ссылкой на CRM (СУЩ-3)")
    answer_note = serializers.CharField(allow_null=True)
    answer_currency = serializers.CharField(allow_null=True)
    answer_source = PriceRequestAnswerSourceSerializer(
        allow_null=True,
        help_text="Ответ внёс сотрудник за партнёра: канал, от кого, когда; у ответа из кабинета — null",
    )
    lines = PriceRequestLineSerializer(many=True)


class PriceRequestListSerializer(serializers.Serializer):
    results = PriceRequestSerializer(many=True)


class OverdueOrderSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=ORDER_STATUSES)
    supplier_name = serializers.CharField()
    expected_date = serializers.DateField()
    days_overdue = serializers.IntegerField()


class OverdueListSerializer(serializers.Serializer):
    results = OverdueOrderSerializer(many=True)


class SupplyTaskSerializer(serializers.Serializer):
    """Строка списка дел снабженца (план 0.7, FR-6): заказ партнёру или заявка на партнёрство."""

    kind = serializers.ChoiceField(
        choices=[
            "send_order",
            "partner_date_change",
            "receive_goods",
            "partner_application",
            "order_shortage",
            "ship_project",
        ],
        help_text="send_order — черновик не отправлен; partner_date_change — партнёр просит перенести дату; "
        "receive_goods — партнёр отгрузил, товар не принят; partner_application — заявка на партнёрство ждёт решения; "
        "order_shortage — по проекту есть непокрытый товар, нужно заказать недостающее; "
        "ship_project — товар в резерве проекта ждёт отгрузки, а со `status` — отгруженный проект ждёт отметки доставки",
    )
    id = serializers.IntegerField(
        help_text="Заказ партнёру, заявка на партнёрство или проект (order_shortage, ship_project)"
    )
    number = serializers.CharField(
        allow_null=True, help_text="Номер заказа или проекта; у заявки на партнёрство — null"
    )
    supplier_name = serializers.CharField(
        allow_blank=True, help_text="Партнёр или компания-заявитель; у строк проекта — пусто"
    )
    client_name = serializers.CharField(
        required=False, allow_blank=True, help_text="order_shortage, ship_project: клиент проекта"
    )
    since = serializers.DateTimeField(allow_null=True, help_text="С какого момента дело ждёт снабженца")
    date = serializers.DateField(
        required=False,
        help_text="partner_date_change: на какую дату просит партнёр; ship_project с отметкой доставки: день отгрузки",
    )
    note = serializers.CharField(
        required=False,
        allow_null=True,
        help_text="Причина переноса, накладная отгрузки, трек отгруженного проекта (когда он один) или номера проектов "
        "черновика, созданного автоматически",
    )
    shipment_count = serializers.IntegerField(
        required=False,
        help_text="ship_project с отметкой: у проекта несколько отгрузок — их число (`note` пуст)",
    )
    status = serializers.CharField(
        required=False,
        help_text="partner_application: submitted или candidate_agreed; send_order: auto — черновик создала система; "
        "order_shortage: reserve — непокрытое есть на складе, нужно зарезервировать; ship_project: in_transit или delivered — "
        "товар уже отгружен, ждёт этой отметки",
    )
    needs_supplier = serializers.BooleanField(
        required=False, help_text="send_order: у черновика не выбран поставщик — сначала выбрать его"
    )
    acting_for = serializers.IntegerField(
        required=False,
        help_text="Строка замещаемого: CRM-id сотрудника, чьё это дело по проекту; нет поля — своё",
    )
    shipped_by_viewer = serializers.BooleanField(
        required=False, help_text="ship_project с отметкой: отгрузил сам смотрящий"
    )


class SupplyTaskListSerializer(serializers.Serializer):
    results = SupplyTaskSerializer(many=True)
    overdue = OverdueOrderSerializer(
        many=True,
        required=False,
        allow_null=True,
        help_text="Только при `with=overdue`: то же, что `/stock/overdue/`; `null` — этому сотруднику он не положен",
    )


# ── запросы ────────────────────────────────────────────────────────────────────────────────────────────────────────


class OrderLineInSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, min_value=1, help_text="Строка этого заказа (правка); без id — новая")
    product_id = serializers.IntegerField(min_value=1)
    name = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")
    article = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    unit = serializers.CharField(required=False, allow_blank=True, max_length=32, default="")
    quantity = QuantityField(min_value=Decimal("0.001"), max_value=Decimal("10000000"))
    unit_price = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=0,
        help_text="Цена поставщика за единицу; ставит только держатель права видеть цены поставщиков",
    )
    deal_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    quote_item_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)


class OrderCreateInSerializer(serializers.Serializer):
    supplier_id = serializers.IntegerField(min_value=1)
    expected_date = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True, max_length=5000, default="")
    partner_note = serializers.CharField(required=False, allow_blank=True, max_length=5000, default="")
    currency = serializers.CharField(required=False, allow_null=True, allow_blank=True, max_length=3)
    lines = OrderLineInSerializer(many=True, allow_empty=False, max_length=200)


class OrderFromDealInSerializer(serializers.Serializer):
    deal_id = serializers.IntegerField(min_value=1)
    supplier_id = serializers.IntegerField(min_value=1)


class OrderPatchInSerializer(serializers.Serializer):
    supplier_id = serializers.IntegerField(required=False, min_value=1)
    expected_date = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True, max_length=5000)
    partner_note = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=5000,
        help_text="Только в черновике: отправленный заказ не меняется",
    )
    currency = serializers.CharField(required=False, allow_null=True, allow_blank=True, max_length=3)
    lines = OrderLineInSerializer(many=True, required=False, allow_empty=False, max_length=200)


class OrderPartnerNameInSerializer(serializers.Serializer):
    """«Как назвать партнёру» для строки заказа (СНАБ-2): то же правило, что у запроса цены."""

    line_id = serializers.IntegerField(min_value=1, help_text="Строка заказа")
    name = serializers.CharField(max_length=500, help_text="Название для партнёра")
    article = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")


class OrderSendInSerializer(serializers.Serializer):
    to_email = serializers.EmailField(required=False, allow_blank=True, default="")
    partner_names = OrderPartnerNameInSerializer(
        many=True,
        required=False,
        max_length=200,
        help_text="Названия для партнёра строк, чьё название — слова клиента; строка без названия не уходит (409 `PARTNER_NAME_REQUIRED`)",
    )


class OrderPriceRequestInSerializer(serializers.Serializer):
    """«Запросить цену» из черновика заказа (СЦ-10): без `line_ids` — все строки без цены."""

    line_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, min_length=1, max_length=100, help_text="Строки заказа"
    )
    note = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")
    to_email = serializers.EmailField(required=False, allow_blank=True, default="")


class OrderExpectedDateInSerializer(serializers.Serializer):
    """ORDER-DATE-1: new expected date of a sent or confirmed order."""

    expected_date = serializers.DateField(help_text="Не раньше сегодня и не та же, что сейчас")
    reason = serializers.CharField(max_length=300, help_text="Кто сообщил и почему; партнёру не уходит")


class OrderConfirmInSerializer(serializers.Serializer):
    expected_date = serializers.DateField(required=False, allow_null=True)
    delivery = serializers.ChoiceField(
        choices=["manual"],
        required=False,
        help_text="ЗАКАЗ-2: как партнёр получил заказ, если письмо не ушло; обязательно в этом случае (409 `DELIVERY_REQUIRED`)",
    )
    delivery_note = serializers.CharField(required=False, allow_blank=True, max_length=300, default="")
    source = serializers.CharField(
        required=False,
        max_length=12,
        help_text="ПАРТНЁР-ЗА-2: как партнёр подтвердил — канал `OnBehalfChannel` (иное — 422); подтверждение записывает сотрудник и при открытом Кабинете. С `source` обязательны `person` и `occurred_on`",
    )
    person = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")
    occurred_on = serializers.DateField(
        required=False, allow_null=True, help_text="Когда партнёр подтвердил; не позже сегодня"
    )
    comment = serializers.CharField(
        required=False, allow_blank=True, max_length=2000, default="", help_text="Внутренний, партнёру не уходит"
    )


class OrderShipInSerializer(serializers.Serializer):
    supplier_doc = serializers.CharField(max_length=100, help_text="Накладная партнёра; одна накладная — один раз")
    source = serializers.CharField(
        max_length=12, help_text="Как партнёр сообщил об отгрузке: канал `OnBehalfChannel` (иное — 422)"
    )
    person = serializers.CharField(max_length=200, help_text="Кто у партнёра сообщил")
    occurred_on = serializers.DateField(help_text="Когда партнёр сообщил; не позже сегодня")
    comment = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=2000,
        default="",
        help_text="Внутренний комментарий; партнёру не уходит (в отличие от `note`)",
    )
    carrier = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    tracking_number = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    shipped_on = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


class OrderCancelInSerializer(serializers.Serializer):
    reason = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=500,
        default="",
        help_text="Причина отмены обязательна: пустая или из пробелов — 409 `CANCEL_REASON_REQUIRED`",
    )


class ReceiptLineInSerializer(serializers.Serializer):
    order_line_id = serializers.IntegerField(min_value=1)
    quantity = QuantityField(min_value=Decimal("0.001"))
    cell = serializers.CharField(required=False, allow_blank=True, max_length=32, default="")
    # ADR-0021: по классу категории; для N не передаются.
    serials = serializers.ListField(
        child=serializers.CharField(max_length=100, allow_blank=True),
        required=False,
        default=list,
        max_length=1000,
        help_text="Серийные номера (S): их число = количеству",
    )
    lot = serializers.CharField(required=False, allow_blank=True, max_length=100, default="", help_text="Партия (L)")
    expiry_date = serializers.DateField(required=False, allow_null=True, default=None, help_text="Годен до (L)")
    doc_number = serializers.CharField(
        required=False, allow_blank=True, max_length=100, default="", help_text="№ сертификата или декларации"
    )
    doc_valid_until = serializers.DateField(
        required=False, allow_null=True, default=None, help_text="Документ соответствия действует до"
    )


class ReceiptInSerializer(serializers.Serializer):
    lines = ReceiptLineInSerializer(many=True, allow_empty=False, max_length=200)
    supplier_doc = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")
    note = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


class PartnerNameInSerializer(serializers.Serializer):
    """«Как назвать партнёру» — название (и артикул), подтверждённые сотрудником вместо слов клиента (В-2)."""

    line_id = serializers.IntegerField(min_value=1, help_text="Строка расчёта")
    name = serializers.CharField(max_length=500, help_text="Название для партнёра; слова клиента — только после правки")
    article = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")


class PriceRequestInSerializer(serializers.Serializer):
    deal_id = serializers.IntegerField(min_value=1)
    supplier_id = serializers.IntegerField(min_value=1)
    line_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=False, max_length=100, help_text="Строки расчёта"
    )
    note = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")
    to_email = serializers.EmailField(required=False, allow_blank=True, default="")
    partner_names = PartnerNameInSerializer(
        many=True,
        required=False,
        max_length=100,
        help_text="Подтверждённые названия для партнёра; строка без карточки каталога без названия не уходит (409 `PARTNER_NAME_REQUIRED`)",
    )


class PriceRequestPreviewLineSerializer(serializers.Serializer):
    quote_item_id = serializers.IntegerField()
    name = serializers.CharField(allow_null=True, help_text="Как увидит партнёр; null — не названа, отправить нельзя")
    article = serializers.CharField(allow_blank=True)
    source = serializers.ChoiceField(
        choices=("card", "staff", "missing"), help_text="card — карточка каталога; staff — подтверждено сотрудником"
    )
    client_name = serializers.CharField(
        allow_blank=True, help_text="Слова клиента из заявки — только сотруднику, партнёру не уходят"
    )
    quantity = QuantityField()
    unit = serializers.CharField(allow_blank=True)


class PriceRequestPreviewSerializer(serializers.Serializer):
    subject = serializers.CharField()
    supplier = OrderSupplierSerializer()
    to_email = serializers.CharField(allow_blank=True)
    note = serializers.CharField(allow_null=True, help_text="Заметка партнёру ровно так, как уйдёт")
    ready = serializers.BooleanField(help_text="У каждой строки есть название для партнёра")
    lines = PriceRequestPreviewLineSerializer(many=True)


class PriceRequestAnswerInSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")


class PriceRequestAnswerLineInSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="Строка запроса")
    unit_price = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0.01"), required=False, allow_null=True
    )
    lead_days = serializers.IntegerField(min_value=0, max_value=3650, required=False, allow_null=True)
    availability = serializers.ChoiceField(choices=("in_stock", "to_order", "out"), required=False, allow_blank=True)
    analogue = serializers.CharField(max_length=300, required=False, allow_blank=True)
    no_offer = serializers.BooleanField(required=False, default=False)


class PriceRequestAnswerOnBehalfInSerializer(serializers.Serializer):
    """Ответ партнёра, который внёс сотрудник: строки, валюта и срок цен, откуда пришёл ответ."""

    lines = PriceRequestAnswerLineInSerializer(many=True, min_length=1, max_length=100)
    note = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")
    currency = serializers.RegexField(r"^[A-Z]{3}$", required=False, allow_null=True)
    valid_until = serializers.DateField(required=False, allow_null=True)
    channel = serializers.ChoiceField(choices=("email", "phone", "messenger", "paper"))
    from_name = serializers.CharField(max_length=200)
    occurred_on = serializers.DateField()
