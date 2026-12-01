"""Закупки (D2-2, SPEC-v3 §7.4 «Склад», integration-map ERP-14): заказы поставщикам (ЗП-ГГГГ-NNN), приёмка, запросы цен.

Заказ поставщику идёт по статусам черновик → отправлен → подтверждён → получен (плюс «отменён»); переход — только
допустимый и под блокировкой строки заказа (`supply.services.orders`), недопустимый — 409. Приёмка частичная: строка
заказа копит `received_quantity`, заказ становится «получен», когда получены все строки. Цены поставщика (`unit_price`)
режутся правилами `supplier_prices` / `quote.view_cost_margin` (`inventory.access.can_see_supplier_prices`).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _


class OrderStatus(models.TextChoices):
    DRAFT = "draft", _("Черновик")
    SENT = "sent", _("Отправлен")
    CONFIRMED = "confirmed", _("Подтверждён")
    RECEIVED = "received", _("Получен")
    CANCELLED = "cancelled", _("Отменён")


#: Допустимые переходы статусов ЗП (SPEC-v3 §7.4); любой другой — 409 `TRANSITION_NOT_ALLOWED`.
TRANSITIONS = {
    OrderStatus.DRAFT: (OrderStatus.SENT, OrderStatus.CANCELLED),
    OrderStatus.SENT: (OrderStatus.CONFIRMED, OrderStatus.CANCELLED),
    OrderStatus.CONFIRMED: (OrderStatus.RECEIVED, OrderStatus.CANCELLED),
    OrderStatus.RECEIVED: (),
    OrderStatus.CANCELLED: (),
}


class SupplierOrder(models.Model):
    number = models.CharField(max_length=32, unique=True, verbose_name=_("Номер заказа поставщику"))
    number_year = models.PositiveIntegerField(editable=False)
    number_seq = models.PositiveIntegerField(editable=False)
    # Только у черновика может быть пустым: автозаказ при принятии КП заводит «Поставщик не выбран» для строк без партнёра
    # (цена вручную), снабженец выбирает поставщика в черновике; отправить заказ без поставщика нельзя.
    supplier = models.ForeignKey(
        "parties.Company",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="supplier_orders",
        verbose_name=_("Поставщик"),
    )
    status = models.CharField(max_length=10, choices=OrderStatus.choices, default=OrderStatus.DRAFT, db_index=True)
    expected_date = models.DateField(null=True, blank=True, db_index=True, verbose_name=_("Ожидаемая дата"))
    currency = models.ForeignKey("core.Currency", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    # Internal staff note: never reaches the partner (order e-mail, partner cabinet) — СЦ-10.
    note = models.TextField(blank=True, default="", verbose_name=_("Примечание"))
    # Text for the partner: goes in the order e-mail and the partner cabinet (СЦ-10); editable while a draft.
    partner_note = models.TextField(blank=True, default="", verbose_name=_("Комментарий партнёру"))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    sent_to = models.EmailField(blank=True, default="", verbose_name=_("Отправлен на адрес"))
    # 0.10 плана 2026-11-12 (FR-12): письмо партнёру уходит через почтовый сервис CRM; итог (отправлено / не отправлено и
    # почему) приходит событием в журнал писем — карточка заказа показывает его, а не «отправлено» заранее.
    sent_mail = models.ForeignKey(
        "core.EmailLog",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Письмо партнёру"),
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # ЗАКАЗ-2: письмо не ушло, а партнёр получил заказ иначе (по телефону) — «Передан вручную» вместо предупреждения о почте.
    handed_manually = models.BooleanField(default=False)
    # ПАРТНЁР-ЗА-2: как партнёр подтвердил (Кабинет — его собственное действие; остальное записал сотрудник).
    confirm_source = models.CharField(max_length=12, blank=True, default="")
    # Та же атрибуция, что у «Отметить за контрагента» КП (`crm.services.quotes.on_behalf`): кто у партнёра сообщил, когда
    # это было (дата события, а не время записи — `confirmed_at`) и внутренний комментарий; партнёру не отдаётся.
    confirm_person = models.CharField(max_length=200, blank=True, default="")
    confirm_occurred_on = models.DateField(null=True, blank=True)
    confirm_comment = models.CharField(max_length=2000, blank=True, default="")
    handed_note = models.CharField(max_length=300, blank=True, default="")
    received_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    cancel_reason = models.CharField(max_length=500, blank=True, default="")
    overdue_notified_at = models.DateTimeField(
        null=True, blank=True, help_text=_("Когда уведомили о просрочке: одно уведомление на заказ")
    )
    # Запрос партнёра на перенос срока (FX-7): `expected_date` меняет только сотрудник, новая дата закрывает запрос.
    partner_requested_date = models.DateField(null=True, blank=True, verbose_name=_("Партнёр просит перенести на"))
    partner_requested_at = models.DateTimeField(null=True, blank=True)
    partner_requested_reason = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        verbose_name = _("Заказ поставщику")
        verbose_name_plural = _("Заказы поставщикам")
        ordering = ["-created_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["number_year", "number_seq"], name="uniq_supplier_order_number")]

    def __str__(self):
        return self.number


class SupplierOrderLine(models.Model):
    order = models.ForeignKey(SupplierOrder, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveIntegerField(default=1)
    product = models.ForeignKey(
        "catalog.Product", null=True, blank=True, on_delete=models.SET_NULL, related_name="supplier_order_lines"
    )
    name = models.CharField(max_length=500)
    name_by_staff = models.BooleanField(
        default=False,
        verbose_name=_("Название задал сотрудник"),
        help_text=_(
            "Название строки написал человек (а не взято из карточки, заведённой расчётом из слов клиента): "
            "только такое название уходит партнёру при неподтверждённой карточке"
        ),
    )
    article = models.CharField(max_length=120, blank=True, default="")
    unit = models.CharField(max_length=32, blank=True, default="")
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    received_quantity = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    unit_price = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True, verbose_name=_("Цена поставщика за единицу")
    )
    deal = models.ForeignKey(
        "sales.Deal",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="supplier_order_lines",
        verbose_name=_("Под проект"),
    )
    quote_item = models.ForeignKey(
        "sales.QuoteItem", null=True, blank=True, on_delete=models.SET_NULL, related_name="supplier_order_lines"
    )
    # ADR-0021 п. 6 (L0-3): цена поставщика, из которой создана строка, — Incoterms и срок цены видны в заказе.
    supplier_offer = models.ForeignKey(
        "catalog.SupplierOffer",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="order_lines",
        verbose_name=_("Цена поставщика"),
    )

    class Meta:
        verbose_name = _("Строка заказа поставщику")
        verbose_name_plural = _("Строки заказов поставщикам")
        ordering = ["order_id", "position", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="supplier_order_line_quantity_positive"),
            models.CheckConstraint(
                condition=Q(received_quantity__lte=models.F("quantity")), name="supplier_order_line_received_le"
            ),
        ]

    @property
    def left(self) -> int:
        return self.quantity - self.received_quantity


class GoodsReceipt(models.Model):
    """Приёмка от поставщика по строкам ЗП (частичная): увеличивает остаток склада."""

    order = models.ForeignKey(SupplierOrder, on_delete=models.PROTECT, related_name="receipts")
    supplier_doc = models.CharField(max_length=100, blank=True, default="", verbose_name=_("Накладная поставщика"))
    note = models.CharField(max_length=500, blank=True, default="")
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Приёмка")
        verbose_name_plural = _("Приёмки")
        ordering = ["-received_at", "-id"]


class GoodsReceiptLine(models.Model):
    receipt = models.ForeignKey(GoodsReceipt, on_delete=models.CASCADE, related_name="lines")
    order_line = models.ForeignKey(SupplierOrderLine, on_delete=models.PROTECT, related_name="receipt_lines")
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    warehouse = models.ForeignKey(
        "inventory.Warehouse", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cell = models.CharField(max_length=32, blank=True, default="")
    # ADR-0021 п. 3 (L0-3): документ соответствия, если категория его требует (запись сертификата — MVP-T1).
    conformity_doc_number = models.CharField(
        max_length=100, blank=True, default="", verbose_name=_("№ сертификата или декларации")
    )
    conformity_doc_valid_until = models.DateField(null=True, blank=True, verbose_name=_("Документ действует до"))

    class Meta:
        verbose_name = _("Строка приёмки")
        verbose_name_plural = _("Строки приёмки")
        ordering = ["receipt_id", "id"]
        constraints = [models.CheckConstraint(condition=Q(quantity__gt=0), name="goods_receipt_line_quantity_positive")]


class OrderLogKind(models.TextChoices):
    CREATED = "created", _("Создан")
    EDITED = "edited", _("Изменён")
    SENT = "sent", _("Отправлен")
    CONFIRMED = "confirmed", _("Подтверждён")
    RECEIPT = "receipt", _("Приёмка")
    RECEIVED = "received", _("Получен")
    CANCELLED = "cancelled", _("Отменён")
    OVERDUE = "overdue", _("Просрочен")


# Каналы — те же, что `crm.services.quotes.on_behalf.CHANNELS` (контракт `OnBehalfChannel`); совпадение держит тест.
STAFF_SOURCES = ("phone", "email", "messenger", "in_person", "paper")
PARTNER_SOURCES = ("cabinet", *STAFF_SOURCES)
SOURCE_WORDS = {
    "phone": "телефон",
    "email": "почта",
    "messenger": "мессенджер",
    "in_person": "лично",
    "paper": "бумага",
}
PERSON_MAX = 200
COMMENT_MAX = 2000


class SupplierOrderShipmentNotice(models.Model):
    """Уведомление партнёра об отгрузке (ASN, FX-7): одна накладная — одна запись на заказ."""

    order = models.ForeignKey(SupplierOrder, on_delete=models.CASCADE, related_name="shipment_notices")
    supplier_doc = models.CharField(max_length=100, verbose_name=_("Накладная"))
    carrier = models.CharField(max_length=120, blank=True, default="")
    tracking_number = models.CharField(max_length=120, blank=True, default="")
    note = models.CharField(max_length=500, blank=True, default="")
    contact = models.ForeignKey("parties.Contact", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # ПАРТНЁР-ЗА-2: отгрузку мог записать сотрудник за партнёра; источник и автор — только для нас, партнёру не отдаются.
    source = models.CharField(max_length=12, default="cabinet")
    source_person = models.CharField(max_length=PERSON_MAX, blank=True, default="")
    occurred_on = models.DateField(null=True, blank=True)
    # Внутренний комментарий сотрудника; `note` выше уходит партнёру, сюда его класть нельзя.
    comment = models.CharField(max_length=COMMENT_MAX, blank=True, default="")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    shipped_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Уведомление об отгрузке")
        verbose_name_plural = _("Уведомления об отгрузке")
        ordering = ["created_at", "id"]
        constraints = [models.UniqueConstraint(fields=["order", "supplier_doc"], name="uniq_shipment_notice_doc")]


class SupplierOrderLog(models.Model):
    """Журнал заказа: любое изменение статуса и приёмка — запись с автором и временем (SPEC-v3 §11.2 п. 8)."""

    order = models.ForeignKey(SupplierOrder, on_delete=models.CASCADE, related_name="log")
    kind = models.CharField(max_length=12, choices=OrderLogKind.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    detail = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Запись журнала заказа")
        verbose_name_plural = _("Журнал заказов поставщикам")
        ordering = ["created_at", "id"]


class PriceRequestStatus(models.TextChoices):
    SENT = "sent", _("Отправлен")
    FAILED = "failed", _("Не отправлен")


class AnswerChannel(models.TextChoices):
    """Как ответ партнёра дошёл до сотрудника, когда его внёс сотрудник («за партнёра»)."""

    EMAIL = "email", _("Письмо")
    PHONE = "phone", _("Звонок")
    MESSENGER = "messenger", _("Мессенджер")
    PAPER = "paper", _("Бумага")


class LineAvailability(models.TextChoices):
    IN_STOCK = "in_stock", _("В наличии")
    TO_ORDER = "to_order", _("Под заказ")
    OUT = "out", _("Нет в наличии")


class PriceRequest(models.Model):
    """Запрос цены у поставщика из расчёта или из черновика заказа (СЦ-10): письмо и журнал — кто, когда, кому, по каким
    строкам. Ответ поставщика из кабинета вписывает цены в строки черновика заказа; иначе вносится вручную."""

    supplier = models.ForeignKey(
        "parties.Company", on_delete=models.PROTECT, related_name="price_requests", verbose_name=_("Поставщик")
    )
    deal = models.ForeignKey(
        "sales.Deal", null=True, blank=True, on_delete=models.SET_NULL, related_name="price_requests"
    )
    supplier_order = models.ForeignKey(
        "supply.SupplierOrder",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="price_requests",
        verbose_name=_("Черновик заказа"),
        help_text=_("СЦ-10: запрос из черновика заказа — ответ партнёра вписывает цены в его строки"),
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    requested_at = models.DateTimeField(auto_now_add=True, db_index=True)
    to_email = models.EmailField()
    subject = models.CharField(max_length=300)
    note = models.CharField(max_length=1000, blank=True, default="")
    status = models.CharField(max_length=8, choices=PriceRequestStatus.choices, db_index=True)
    error = models.CharField(max_length=500, blank=True, default="")
    # ФРОНТ-1.6: строка журнала писем этого запроса — итог письма читается по ней, а не по адресу и времени
    email_log = models.ForeignKey(
        "core.EmailLog", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name=_("Письмо")
    )
    answered_at = models.DateTimeField(null=True, blank=True)
    answered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    answer_note = models.CharField(max_length=1000, blank=True, default="")
    # ЦЕНА-ОТВЕТ: «Цена действует до», указанная в ответе, — чтобы позднее сопоставление строки перенесло срок в предложение
    answer_valid_until = models.DateField(null=True, blank=True)
    answer_currency = models.ForeignKey(
        "core.Currency", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # ПАРТНЁР-ЗА-1: ответ внёс сотрудник за партнёра. `answered_by` остаётся пустым, как у ответа из кабинета (там он —
    # отметка «ответ получен» без цен); кто внёс и откуда пришёл ответ — здесь.
    answered_on_behalf_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    answer_source = models.CharField(max_length=10, choices=AnswerChannel.choices, blank=True, default="")
    answer_source_from = models.CharField(max_length=200, blank=True, default="")
    answer_source_date = models.DateField(null=True, blank=True)

    class Meta:
        verbose_name = _("Запрос цены поставщику")
        verbose_name_plural = _("Запросы цен поставщикам")
        ordering = ["-requested_at", "-id"]


class PriceRequestLine(models.Model):
    request = models.ForeignKey(PriceRequest, on_delete=models.CASCADE, related_name="lines")
    quote_item = models.ForeignKey(
        "sales.QuoteItem", null=True, blank=True, on_delete=models.SET_NULL, related_name="price_request_lines"
    )
    order_line = models.ForeignKey(
        "supply.SupplierOrderLine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="price_request_lines",
        verbose_name=_("Строка черновика заказа"),
    )
    product = models.ForeignKey(
        "catalog.Product", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name=_("Товар")
    )
    name = models.CharField(max_length=500)
    article = models.CharField(max_length=120, blank=True, default="")
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    unit = models.CharField(max_length=32, blank=True, default="")
    answer_price = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    # ДК-5: срок поставки по строке в днях — партнёр называет его в ответе по личной ссылке.
    answer_lead_days = models.PositiveIntegerField(null=True, blank=True, verbose_name=_("Срок поставки, дней"))
    answer_availability = models.CharField(max_length=10, choices=LineAvailability.choices, blank=True, default="")
    answer_analogue = models.CharField(max_length=300, blank=True, default="")
    answer_no_offer = models.BooleanField(default=False)

    class Meta:
        ordering = ["request_id", "id"]
