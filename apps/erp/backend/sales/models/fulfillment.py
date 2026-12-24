from django.db import models
from django.utils.translation import gettext_lazy as _

from core.storage import fulfillment_pdf_path, get_private_storage

from .lookups import FulfillmentStatus


class Fulfillment(models.Model):
    """Исполнение сделки после подписания: отгрузка, доставка, приёмка."""

    deal = models.OneToOneField(
        "sales.Deal",
        on_delete=models.CASCADE,
        related_name="fulfillment",
        verbose_name=_("Сделка"),
    )
    contract = models.ForeignKey(
        "sales.Contract",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fulfillments",
    )
    status = models.ForeignKey(
        FulfillmentStatus,
        on_delete=models.PROTECT,
        related_name="fulfillments",
        null=True,
        db_index=True,
        verbose_name=_("Статус"),
    )
    shipped_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    #: The one record of «the client has been told» (OUT-C2), shared by the letter, the bot and the warning. It keeps the
    #: `updated_at` of the change that announced the stage and survives rolling the status back.
    shipment_announced_at = models.DateTimeField(null=True, blank=True, editable=False)
    delivery_announced_at = models.DateTimeField(null=True, blank=True, editable=False)
    expected_delivery_date = models.DateField(null=True, blank=True)
    tracking_number = models.CharField(max_length=128, blank=True)
    carrier = models.CharField(max_length=128, blank=True)
    notes = models.TextField(blank=True)
    note_number = models.CharField(max_length=64, blank=True, default="", verbose_name=_("Номер накладной"))
    pdf_file = models.FileField(upload_to=fulfillment_pdf_path, storage=get_private_storage, null=True, blank=True)
    delivery_proof = models.ForeignKey(
        "sourcing.Attachment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("Подтверждение доставки"),
        help_text=_("Подписанная накладная, фото или PDF при отметке «Доставлено» (L0-1)"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Исполнение сделки")
        verbose_name_plural = _("Исполнение сделок")

    def __str__(self):
        code = self.status.code if self.status_id else "—"
        return f"Fulfillment #{self.deal_id} ({code})"
