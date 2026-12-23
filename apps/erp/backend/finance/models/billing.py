from decimal import Decimal

import pghistory
import pgtrigger
from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.models import Currency
from core.storage import (
    act_pdf_path,
    get_private_storage,
    invoice_pdf_path,
    payment_confirmation_path,
    payment_proof_path,
    payment_receipt_path,
)

from .lookups import ActStatus, InvoiceStatus


# Financial records are the most audit-critical entities — track an immutable
# row-history (snapshot on insert/update + the pre-update row) like Deal/Quote do.
@pghistory.track(
    pghistory.RowEvent("invoice.snapshot", row=pghistory.New, operation=pgtrigger.Insert | pgtrigger.Update),
    pghistory.RowEvent("invoice.before_update", row=pghistory.Old, operation=pgtrigger.Update),
)
class Invoice(models.Model):
    """Инвойс на оплату по контракту."""

    deal = models.ForeignKey(
        "sales.Deal",
        on_delete=models.PROTECT,
        related_name="invoices",
        verbose_name=_("Сделка"),
    )
    contract = models.ForeignKey(
        "sales.Contract",
        on_delete=models.PROTECT,
        related_name="invoices",
        null=True,
        blank=True,
        verbose_name=_("Контракт"),
    )
    number = models.CharField(max_length=64, unique=True, verbose_name=_("Номер инвойса"))
    status = models.ForeignKey(
        InvoiceStatus,
        on_delete=models.PROTECT,
        related_name="invoices",
        null=True,
        db_index=True,
        verbose_name=_("Статус"),
    )
    issued_at = models.DateField(null=True, blank=True, verbose_name=_("Дата выставления"))
    sent_to_client_at = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Передан клиенту"),
        help_text=_(
            "Дата отправки счёта клиенту через окно «Отправка». Пока пусто, клиент счёта не видит: ни в Кабинете, "
            "ни в сводке бота, ни в напоминании об оплате. Выставление счёта признак не ставит."
        ),
    )
    due_date = models.DateField(null=True, blank=True, verbose_name=_("Срок оплаты"))
    due_date_is_manual = models.BooleanField(
        default=False,
        verbose_name=_("Срок оплаты задан вручную"),
        help_text=_("Установлен продавцом явно — не пересчитывается при выставлении счёта"),
    )
    payment_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Напоминание об оплате отправлено"),
    )

    subtotal_excl_vat = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    vat_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_incl_vat = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    amount_paid = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    currency = models.ForeignKey(
        Currency,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    pdf_file = models.FileField(
        upload_to=invoice_pdf_path,
        storage=get_private_storage,
        null=True,
        blank=True,
    )
    frozen_template_body = models.TextField(blank=True, default="")
    frozen_bank_details = models.TextField(
        blank=True,
        default="",
        verbose_name="Платёжные реквизиты (снимок)",
        help_text="Реквизиты продавца на момент выставления счёта",
    )
    notes = models.TextField(blank=True)

    # Регламентированная официальная подпись (SIGN-4, ADR-0024)
    verification_code = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name=_("Код проверки подлинности"),
        help_text=_("10-значный криптографический код проверки (ADR-0024, SIGN-4)"),
    )
    signatory_name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("ФИО подписанта"),
    )
    signatory_position = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Должность подписанта"),
    )
    signatory_basis = models.CharField(
        max_length=32,
        blank=True,
        default="",
        choices=[("charter", _("Устав")), ("order", _("Приказ")), ("power_of_attorney", _("Доверенность"))],
        verbose_name=_("Основание полномочия"),
    )
    signatory_basis_text = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Формулировка основания"),
    )
    signed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Дата и время подписания"),
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invoices_created",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Инвойс")
        verbose_name_plural = _("Инвойсы")
        ordering = ["-created_at"]

    def __str__(self):
        return f"Invoice {self.number}"

    @property
    def status_code(self):
        """Null-safe status code — status is a FK lookup now (F5.4)."""
        return self.status.code if self.status_id else None

    @property
    def balance_due(self) -> Decimal:
        return Decimal(self.total_incl_vat) - Decimal(self.amount_paid or 0)


class InvoiceItem(models.Model):
    """Позиция инвойса (копия QuoteItem на момент выставления)."""

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name=_("Инвойс"),
    )
    description = models.CharField(max_length=500)
    # ADR-0027 п. 1: строка счёта ссылается на карточку каталога. PROTECT — выставленный счёт не теряет позицию;
    # NULL остаётся только у строк, заведённых до перехода (перенос — миграция finance 0007).
    product = models.ForeignKey(
        "catalog.Product",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="invoice_items",
        verbose_name=_("Карточка каталога"),
    )
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=Decimal("1"))  # ADR-0027 п. 9
    # ADR-0027 п. 10: код единицы по справочнику и подпись, как в строке КП.
    unit = models.CharField(max_length=32, blank=True, default="", verbose_name=_("Единица измерения"))
    unit_code = models.CharField(max_length=8, blank=True, default="", verbose_name=_("Код ед. изм. (UN/ECE Rec 20)"))
    unit_price_excl_vat = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    line_total_excl_vat = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    source_quote_item = models.ForeignKey(
        "sales.QuoteItem",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        verbose_name = _("Позиция инвойса")
        verbose_name_plural = _("Позиции инвойсов")

    def __str__(self):
        return f"{self.description} x{self.quantity}"


@pghistory.track(
    pghistory.RowEvent("payment.snapshot", row=pghistory.New, operation=pgtrigger.Insert | pgtrigger.Update),
    pghistory.RowEvent("payment.before_update", row=pghistory.Old, operation=pgtrigger.Update),
)
class Payment(models.Model):
    """Платёж по инвойсу."""

    METHOD_CHOICES = [
        ("BANK_TRANSFER", _("Банковский перевод")),
        ("CARD", _("Банковская карта")),
        ("CASH", _("Наличные")),
        ("OTHER", _("Другое")),
    ]

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name="payments",
        verbose_name=_("Инвойс"),
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    method = models.CharField(max_length=20, choices=METHOD_CHOICES, default="BANK_TRANSFER")
    paid_at = models.DateField(verbose_name=_("Дата платежа"))
    reference = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Референс / номер операции"),
    )
    receipt_number = models.CharField(max_length=64, blank=True, default="", verbose_name=_("Номер квитанции"))
    pdf_file = models.FileField(upload_to=payment_receipt_path, storage=get_private_storage, null=True, blank=True)
    proof_file = models.FileField(
        upload_to=payment_proof_path,
        storage=get_private_storage,
        null=True,
        blank=True,
        verbose_name=_("Подтверждение"),
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Платёж")
        verbose_name_plural = _("Платежи")
        ordering = ["-paid_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["invoice", "reference"],
                condition=~models.Q(reference=""),
                name="uniq_payment_invoice_reference",
            ),
        ]

    def __str__(self):
        return f"Payment {self.amount} on {self.paid_at}"


class PaymentConfirmation(models.Model):
    """Платёжка клиента на подтверждение (SPEC-v3 §2.1 «Платёжка», integration-map ERP-04).

    Файл платёжного поручения, приложенный клиентом (кабинет, бот, почта) или бухгалтером (`MANUAL`): сам по себе деньгами
    не является. Деньги — `Payment`, который записывает бухгалтер, сверив платёжку с выпиской банка («Подтвердить оплату»).
    Пока платёжка `PENDING`, счёт в разделе «Счета и оплаты» стоит на вкладке «Платёжки на подтверждение».
    """

    class Source(models.TextChoices):
        CABINET = "CABINET", _("Кабинет клиента")
        BOT = "BOT", _("Telegram-бот")
        EMAIL = "EMAIL", _("Почта")
        MANUAL = "MANUAL", _("Приложил бухгалтер")

    class Status(models.TextChoices):
        PENDING = "PENDING", _("Ждёт подтверждения")
        CONFIRMED = "CONFIRMED", _("Оплата подтверждена")

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="confirmations")
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.MANUAL)
    file = models.FileField(upload_to=payment_confirmation_path, storage=get_private_storage)
    original_name = models.CharField(max_length=255, blank=True, default="")
    claimed_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_("Сумма по словам клиента"),
        help_text=_("Что указал клиент; не доверяется: сумму подтверждает бухгалтер по выписке"),
    )
    claimed_date = models.DateField(null=True, blank=True, verbose_name=_("Дата платежа по словам клиента"))
    note = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment = models.OneToOneField(
        Payment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmation",
        verbose_name=_("Платёж, который подтвердил эту платёжку"),
    )
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Приложил сотрудник"),
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("Платёжка клиента")
        verbose_name_plural = _("Платёжки клиентов")
        ordering = ["received_at", "id"]

    def __str__(self):
        return f"PaymentConfirmation {self.pk} ({self.status})"


@pghistory.track(
    pghistory.RowEvent("act.snapshot", row=pghistory.New, operation=pgtrigger.Insert | pgtrigger.Update),
    pghistory.RowEvent("act.before_update", row=pghistory.Old, operation=pgtrigger.Update),
)
class Act(models.Model):
    """Акт выполненных работ / приёма-передачи."""

    deal = models.ForeignKey(
        "sales.Deal",
        on_delete=models.PROTECT,
        related_name="acts",
        verbose_name=_("Сделка"),
    )
    contract = models.ForeignKey(
        "sales.Contract",
        on_delete=models.PROTECT,
        related_name="acts",
        null=True,
        blank=True,
    )
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="acts",
    )
    number = models.CharField(max_length=64, unique=True, verbose_name=_("Номер акта"))
    status = models.ForeignKey(
        ActStatus,
        on_delete=models.PROTECT,
        related_name="acts",
        null=True,
        db_index=True,
        verbose_name=_("Статус"),
    )
    issued_at = models.DateField(null=True, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    issuer_signer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="acts_issued",
        verbose_name=_("Выпустил (сторона исполнителя)"),
    )
    issuer_signed_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Выпущен"))
    acceptor_signer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="acts_accepted",
        verbose_name=_("Принял (сторона заказчика)"),
    )
    acceptor_signed_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Принят"))
    rejection_reason = models.TextField(
        blank=True,
        verbose_name=_("Причина отклонения"),
        help_text=_("Заполняется, когда заказчик отклоняет акт: основание попадает в аудит"),
    )
    cancellation_reason = models.TextField(
        blank=True,
        verbose_name=_("Причина аннулирования"),
        help_text=_(
            "Заполняется, когда акт аннулирует ВЫПУСТИВШАЯ сторона. Отдельно от причины "
            "отклонения: отклонение — ответ заказчика, аннулирование — отзыв исполнителя, и "
            "смешивать их в одном поле значит терять, кто именно закрыл документ."
        ),
    )
    reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Напоминание отправлено"),
    )
    sent_to_client_at = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Передан клиенту"),
        help_text=_(
            "Дата первой отправки акта клиенту через окно «Отправка». Пока пусто, клиент выпущенный акт не видит: ни в "
            "Кабинете, ни в сводке бота. Выпуск признак не ставит, повторный выпуск снимает."
        ),
    )

    pdf_file = models.FileField(
        upload_to=act_pdf_path,
        storage=get_private_storage,
        null=True,
        blank=True,
    )
    frozen_template_body = models.TextField(blank=True, default="")
    wording_selections = models.JSONField(default=dict, blank=True, verbose_name=_("Формулировки акта"))
    signed_file = models.FileField(
        upload_to=act_pdf_path,
        storage=get_private_storage,
        null=True,
        blank=True,
    )
    notes = models.TextField(blank=True)

    # Регламентированная официальная подпись (SIGN-4, ADR-0024)
    verification_code = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name=_("Код проверки подлинности"),
        help_text=_("10-значный криптографический код проверки (ADR-0024, SIGN-4)"),
    )
    signatory_name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("ФИО подписанта"),
    )
    signatory_position = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Должность подписанта"),
    )
    signatory_basis = models.CharField(
        max_length=32,
        blank=True,
        default="",
        choices=[("charter", _("Устав")), ("order", _("Приказ")), ("power_of_attorney", _("Доверенность"))],
        verbose_name=_("Основание полномочия"),
    )
    signatory_basis_text = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Формулировка основания"),
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Акт")
        verbose_name_plural = _("Акты")
        ordering = ["-created_at"]

    @property
    def status_code(self):
        """Null-safe status code — status is a FK lookup now (F5.4)."""
        return self.status.code if self.status_id else None

    @property
    def is_fully_signed(self) -> bool:
        """Согласован обеими сторонами — зеркало `Contract.is_fully_signed`."""
        return self.status_code == "SIGNED" and bool(self.issuer_signed_at and self.acceptor_signed_at)

    def __str__(self):
        return f"Act {self.number} ({self.status_code})"
