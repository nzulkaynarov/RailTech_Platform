"""Сериализаторы раздела «Мои товары» партнёра (PART-2): форма ответа = `components.schemas` `erp-portal.yaml`.

Ключи перечислены явно, как у остальных сериализаторов портала: лишнее поле (чужая цена, закупка, поставщик) в ответ не
попадёт, даже если проекция его отдаст.
"""

from decimal import Decimal

from portal.serializers import MoneySerializer
from portal.services.partner_products import MAX_BATCH
from rest_framework import serializers

from catalog.models.reviews import ISSUE_FIELDS
from core.quantity import QuantityField


class PartnerOfferSerializer(serializers.Serializer):
    price = MoneySerializer(allow_null=True)
    valid_from = serializers.DateField(allow_null=True)
    valid_until = serializers.DateField(allow_null=True)
    delivery_basis = serializers.CharField(allow_null=True)
    min_order_qty = serializers.IntegerField()
    confirmed_at = serializers.DateTimeField(allow_null=True)
    freshness = serializers.ChoiceField(choices=["fresh", "expiring", "stale", "expired"])


class PartnerMissingSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()


class PartnerIssueSerializer(serializers.Serializer):
    field = serializers.ChoiceField(choices=list(ISSUE_FIELDS))
    comment = serializers.CharField()


class PartnerProductSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    brand = serializers.CharField(allow_null=True)
    manufacturer_part_number = serializers.CharField(allow_blank=True)
    category = serializers.CharField(allow_null=True)
    status = serializers.ChoiceField(choices=["draft", "review", "returned", "published", "matched", "set_aside"])
    status_name = serializers.CharField(allow_null=True, required=False)
    return_reason = serializers.CharField(allow_null=True)
    return_issues = PartnerIssueSerializer(many=True)
    completeness = serializers.IntegerField()
    offer = PartnerOfferSerializer(allow_null=True)
    has_pending_change = serializers.BooleanField()
    is_own = serializers.BooleanField()
    can_submit = serializers.BooleanField()
    updated_at = serializers.DateTimeField()
    photo = serializers.IntegerField(
        allow_null=True, required=False, help_text="Id главного фото (ЕД-4): миниатюра — items/{id}/thumbnail"
    )


class PartnerReviewEntrySerializer(serializers.Serializer):
    submitted_at = serializers.DateTimeField()
    decision = serializers.ChoiceField(choices=["pending", "published", "returned", "cancelled"])
    reason = serializers.CharField(allow_blank=True)
    issues = PartnerIssueSerializer(many=True)
    decided_at = serializers.DateTimeField(allow_null=True)


class PartnerProductDocumentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.CharField()
    kind_name = serializers.CharField()
    title = serializers.CharField()
    number = serializers.CharField(allow_blank=True)
    issued_by = serializers.CharField(allow_blank=True)
    issued_at = serializers.DateField(allow_null=True)
    valid_until = serializers.DateField(allow_null=True)
    original_name = serializers.CharField()
    size_bytes = serializers.IntegerField()
    status = serializers.ChoiceField(choices=["pending", "approved", "rejected"])
    can_delete = serializers.BooleanField()
    created_at = serializers.DateTimeField()


class PartnerProductDetailSerializer(PartnerProductSerializer):
    description = serializers.CharField(allow_blank=True)
    hs_code = serializers.CharField(allow_blank=True)
    uom = serializers.CharField(allow_null=True)
    missing = PartnerMissingSerializer(many=True)
    history = PartnerReviewEntrySerializer(many=True)
    documents = PartnerProductDocumentSerializer(many=True)


class PartnerDocumentUploadRequestSerializer(serializers.Serializer):
    upload_id = serializers.CharField(required=False, allow_blank=True, default="")
    kind = serializers.CharField(required=False, default="certificate")
    title = serializers.CharField(max_length=255)
    number = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    issued_by = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    issued_at = serializers.DateField(required=False, allow_null=True)
    valid_until = serializers.DateField(required=False, allow_null=True)


class PartnerStatusCountsSerializer(serializers.Serializer):
    all = serializers.IntegerField()
    draft = serializers.IntegerField()
    review = serializers.IntegerField()
    returned = serializers.IntegerField()
    published = serializers.IntegerField()
    matched = serializers.IntegerField()


class PartnerAttentionSerializer(serializers.Serializer):
    expired = serializers.IntegerField()
    stale = serializers.IntegerField()
    expiring = serializers.IntegerField()


class PartnerConfirmScopeSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    waiting = PartnerStatusCountsSerializer()


class PartnerProductPageSerializer(serializers.Serializer):
    items = PartnerProductSerializer(many=True)
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    total = serializers.IntegerField()
    counts = PartnerStatusCountsSerializer()
    attention = PartnerAttentionSerializer()
    confirm = PartnerConfirmScopeSerializer()


class PartnerItemErrorSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField(required=False, allow_blank=True)

    def get_fields(self):
        # `fields` — имя из контракта, а атрибутом класса его не объявить: так называется метод DRF
        declared = super().get_fields()
        declared["fields"] = serializers.ListField(child=serializers.CharField(), required=False)
        return declared


class _IdsOrAllSerializer(serializers.Serializer):
    ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), min_length=1, max_length=MAX_BATCH, required=False
    )
    all = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        # Ровно одно из двух: список карточек или «всё своей компании».
        if bool(attrs.get("ids")) == bool(attrs.get("all")):
            raise serializers.ValidationError("VALIDATION_ERROR")
        return attrs


class PartnerSubmitRequestSerializer(_IdsOrAllSerializer):
    pass


class PartnerSubmitResultSerializer(serializers.Serializer):
    submitted = serializers.ListField(child=serializers.IntegerField())
    errors = PartnerItemErrorSerializer(many=True)


class PartnerConfirmRequestSerializer(_IdsOrAllSerializer):
    pass


class PartnerConfirmResultSerializer(serializers.Serializer):
    confirmed = serializers.IntegerField()
    expired = serializers.IntegerField()
    errors = PartnerItemErrorSerializer(many=True)


class PriceListAcceptedSerializer(serializers.Serializer):
    task_id = serializers.CharField()


class PriceListIssueSerializer(serializers.Serializer):
    row = serializers.IntegerField()
    field = serializers.CharField(allow_null=True)
    code = serializers.CharField()
    value = serializers.CharField(allow_null=True)


class PriceListProposalSerializer(serializers.Serializer):
    row = serializers.IntegerField()
    field = serializers.CharField()


class PriceListMissingSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    count = serializers.IntegerField()


class PriceListReportSerializer(serializers.Serializer):
    dry_run = serializers.BooleanField()
    created = serializers.IntegerField()
    updated = serializers.IntegerField()
    offers_created = serializers.IntegerField()
    offers_updated = serializers.IntegerField()
    proposal_count = serializers.IntegerField()
    proposals = PriceListProposalSerializer(many=True)
    error_count = serializers.IntegerField()
    errors = PriceListIssueSerializer(many=True)
    warning_count = serializers.IntegerField()
    warnings = PriceListIssueSerializer(many=True)
    rows_truncated = serializers.IntegerField()
    unpublishable = serializers.IntegerField()
    missing_breakdown = PriceListMissingSerializer(many=True)


class PriceListTaskSerializer(serializers.Serializer):
    task_id = serializers.CharField()
    status = serializers.ChoiceField(choices=["pending", "running", "completed", "failed"])
    error = serializers.CharField(allow_null=True)
    report = PriceListReportSerializer(allow_null=True)


class PartnerOrderListItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=["draft", "sent", "confirmed", "received", "cancelled"])
    shipped = serializers.BooleanField(
        help_text="Партнёр сообщил об отгрузке, товар ещё не принят: «Отгружен партнёром», кнопка «Отгрузить» не нужна"
    )
    expected_date = serializers.DateField(allow_null=True)
    created_at = serializers.DateTimeField()
    sent_at = serializers.DateTimeField(allow_null=True)
    confirmed_at = serializers.DateTimeField(allow_null=True)
    received_at = serializers.DateTimeField(allow_null=True)
    cancelled_at = serializers.DateTimeField(allow_null=True)
    lines_count = serializers.IntegerField()
    total_amount = serializers.CharField()
    currency = serializers.CharField(allow_null=True)


class PartnerOrderStatusCountsSerializer(serializers.Serializer):
    all = serializers.IntegerField()
    sent = serializers.IntegerField()
    confirmed = serializers.IntegerField()
    received = serializers.IntegerField()
    cancelled = serializers.IntegerField()


class PartnerOrderPageSerializer(serializers.Serializer):
    items = PartnerOrderListItemSerializer(many=True)
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    total = serializers.IntegerField()
    counts = PartnerOrderStatusCountsSerializer()


class PartnerOrderLineItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    position = serializers.IntegerField()
    product_id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)
    unit = serializers.CharField(allow_blank=True)
    quantity = QuantityField()
    received_quantity = QuantityField()
    unit_price = serializers.CharField()
    total_price = serializers.CharField()


class PartnerOrderLogItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.CharField()
    created_at = serializers.DateTimeField()


class PartnerOrderReceiptLineItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    order_line_id = serializers.IntegerField()
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)
    quantity = QuantityField()
    unit = serializers.CharField(allow_blank=True)
    warehouse_name = serializers.CharField(allow_blank=True, default="")
    conformity_doc_number = serializers.CharField(allow_blank=True)
    conformity_doc_valid_until = serializers.DateField(allow_null=True)


class PartnerOrderReceiptItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    supplier_doc = serializers.CharField(allow_blank=True)
    received_at = serializers.DateTimeField()
    lines = PartnerOrderReceiptLineItemSerializer(many=True)


class PartnerShipmentNoticeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    supplier_doc = serializers.CharField()
    carrier = serializers.CharField(allow_blank=True)
    tracking_number = serializers.CharField(allow_blank=True)
    note = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()


class PartnerOrderDateChangeSerializer(serializers.Serializer):
    requested_date = serializers.DateField()
    reason = serializers.CharField(allow_blank=True)
    requested_at = serializers.DateTimeField()


class PartnerOrderDetailSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=["draft", "sent", "confirmed", "received", "cancelled"])
    shipped = serializers.BooleanField(
        help_text="Партнёр сообщил об отгрузке, товар ещё не принят: «Отгружен партнёром», кнопка «Отгрузить» не нужна"
    )
    expected_date = serializers.DateField(allow_null=True)
    created_at = serializers.DateTimeField()
    sent_at = serializers.DateTimeField(allow_null=True)
    confirmed_at = serializers.DateTimeField(allow_null=True)
    received_at = serializers.DateTimeField(allow_null=True)
    cancelled_at = serializers.DateTimeField(allow_null=True)
    note = serializers.CharField(allow_blank=True)
    total_amount = serializers.CharField()
    currency = serializers.CharField(allow_null=True)
    date_change = PartnerOrderDateChangeSerializer(allow_null=True)
    lines = PartnerOrderLineItemSerializer(many=True)
    logs = PartnerOrderLogItemSerializer(many=True)
    receipts = PartnerOrderReceiptItemSerializer(many=True)
    shipment_notices = PartnerShipmentNoticeSerializer(many=True)


class PartnerOrderConfirmRequestSerializer(serializers.Serializer):
    expected_date = serializers.DateField()


class PartnerOrderDateChangeRequestSerializer(serializers.Serializer):
    requested_date = serializers.DateField()
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class PartnerShipmentNoticeRequestSerializer(serializers.Serializer):
    supplier_doc = serializers.CharField(max_length=100, min_length=1)
    carrier = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    tracking_number = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class PartnerPriceRequestListItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    requested_at = serializers.DateTimeField()
    subject = serializers.CharField()
    status = serializers.ChoiceField(choices=["sent", "failed", "answered"])
    lines_count = serializers.IntegerField()
    answered_at = serializers.DateTimeField(allow_null=True)


class PartnerPriceRequestStatusCountsSerializer(serializers.Serializer):
    all = serializers.IntegerField()
    sent = serializers.IntegerField()
    answered = serializers.IntegerField()


class PartnerPriceRequestPageSerializer(serializers.Serializer):
    items = PartnerPriceRequestListItemSerializer(many=True)
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    total = serializers.IntegerField()
    counts = PartnerPriceRequestStatusCountsSerializer()


class PartnerPriceRequestLineItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)
    quantity = QuantityField()
    unit = serializers.CharField(allow_blank=True)
    answer_price = serializers.CharField(allow_null=True)


class PartnerPriceRequestDetailSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    requested_at = serializers.DateTimeField()
    subject = serializers.CharField()
    note = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=["sent", "failed", "answered"])
    answered_at = serializers.DateTimeField(allow_null=True)
    answer_note = serializers.CharField(allow_blank=True)
    answer_currency = serializers.CharField(allow_null=True)
    lines = PartnerPriceRequestLineItemSerializer(many=True)


class PartnerPriceResponseLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    unit_price = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))


class PartnerPriceRequestResponseSerializer(serializers.Serializer):
    answer_note = serializers.CharField(max_length=1000, min_length=1)
    currency = serializers.RegexField(r"^[A-Z]{3}$", required=False)
    valid_until = serializers.DateField(required=False, allow_null=True)
    lines = PartnerPriceResponseLineSerializer(many=True, required=False, max_length=100)


class PartnerFinanceBalanceSerializer(serializers.Serializer):
    currency = serializers.CharField(allow_null=True)
    ordered_total = serializers.CharField()
    received_total = serializers.CharField()
    in_transit_total = serializers.CharField()
    orders_count = serializers.IntegerField()


class PartnerFinanceScorecardSerializer(serializers.Serializer):
    otif_rate = serializers.FloatField(allow_null=True)
    rfq_response_rate = serializers.FloatField(allow_null=True)
    rfq_avg_response_hours = serializers.FloatField(allow_null=True)
    price_freshness_rate = serializers.FloatField(allow_null=True)
    otif_orders_count = serializers.IntegerField()
    total_rfqs_count = serializers.IntegerField()
    active_offers_count = serializers.IntegerField()


class PartnerSettlementLineSerializer(serializers.Serializer):
    order_id = serializers.IntegerField()
    order_number = serializers.CharField()
    order_date = serializers.DateTimeField()
    status = serializers.ChoiceField(choices=["draft", "sent", "confirmed", "received", "cancelled"])
    currency = serializers.CharField(allow_null=True)
    ordered_amount = serializers.CharField()
    received_amount = serializers.CharField()
    in_transit_amount = serializers.CharField()
    receipts_count = serializers.IntegerField()


class PartnerFinanceSummarySerializer(serializers.Serializer):
    balances = PartnerFinanceBalanceSerializer(many=True)
    scorecard = PartnerFinanceScorecardSerializer()
    settlements = PartnerSettlementLineSerializer(many=True)
    settlements_total = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
