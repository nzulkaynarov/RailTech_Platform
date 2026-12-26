"""Integration serializers (CONTRACTS §0, §2, packages/contracts/openapi/erp-integration.yaml).

Строгая валидация и сериализация схем для API взаимодействия CRM → ERP.
"""

from __future__ import annotations

from django.core.validators import RegexValidator
from rest_framework import serializers
from sales.models import DeliveryLineStatus

from accounts.constants import BackofficeRoleCode, Permission

from .services import stages


class MoneySerializer(serializers.Serializer):
    """Сумма денег по стандарту OpenAPI erp-integration.yaml."""

    amount = serializers.CharField()
    currency = serializers.CharField()


class ContactInSerializer(serializers.Serializer):
    crm_contact_id = serializers.IntegerField()
    name = serializers.CharField(max_length=200)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, allow_null=True, default="")
    email = serializers.EmailField(required=False, allow_blank=True, allow_null=True, default="")
    telegram_user_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    language = serializers.ChoiceField(choices=["ru", "uz", "en"])
    is_primary = serializers.BooleanField()
    preferred_channel = serializers.ChoiceField(choices=["telegram", "email", "both"])


class ContactSerializer(ContactInSerializer):
    erp_contact_id = serializers.IntegerField()
    erp_company_id = serializers.IntegerField()
    cabinet_invited_at = serializers.DateTimeField(allow_null=True, required=False)


class CompanyContactSerializer(serializers.Serializer):
    erp_contact_id = serializers.IntegerField()
    erp_person_id = serializers.IntegerField(allow_null=True)
    crm_contact_id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    email = serializers.CharField(allow_null=True)
    phone = serializers.CharField(allow_null=True)
    position = serializers.CharField(allow_null=True)
    archived = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class ContactChangesSerializer(serializers.Serializer):
    """Только изменённые поля; пустая строка — стереть (имя не стирается)."""

    name = serializers.CharField(max_length=255, required=False)
    position = serializers.CharField(max_length=255, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=50, required=False, allow_blank=True)


class ContactEditInSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    previous_email = serializers.CharField(required=False, allow_blank=True, max_length=254)
    changes = ContactChangesSerializer()


class AttachmentInSerializer(serializers.Serializer):
    name = serializers.CharField()
    url = serializers.URLField()
    content_type = serializers.CharField(required=False, allow_blank=True, default="")
    size_bytes = serializers.IntegerField(min_value=0, required=False, default=0)


class HandoffCompanyInSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=300)
    inn = serializers.CharField(max_length=20, required=False, allow_blank=True, allow_null=True, default="")
    segment = serializers.CharField(max_length=100, required=False, allow_blank=True, allow_null=True, default="")
    language = serializers.ChoiceField(choices=["ru", "uz", "en"])


class HandoffNeedInSerializer(serializers.Serializer):
    summary = serializers.CharField(max_length=5000)
    product_interest = serializers.ListField(child=serializers.CharField(), required=False, default=list)
    attachments = serializers.ListField(child=AttachmentInSerializer(), required=False, default=list)


class HandoffOwnerInSerializer(serializers.Serializer):
    crm_user_id = serializers.IntegerField()
    name = serializers.CharField()


class HandoffConsentInSerializer(serializers.Serializer):
    given_at = serializers.DateTimeField()
    version = serializers.CharField()


class HandoffInviteInSerializer(serializers.Serializer):
    channels = serializers.ListField(child=serializers.ChoiceField(choices=["telegram", "email"]))
    # PARTNER-GUARD: `false` — приглашение в кабинет не отправлять (передача и заявка — как обычно)
    send = serializers.BooleanField(required=False, default=True)


class HandoffRequestSerializer(serializers.Serializer):
    crm_client_id = serializers.IntegerField()
    crm_lead_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    company = HandoffCompanyInSerializer()
    contacts = serializers.ListField(child=ContactInSerializer(), min_length=1)
    need = HandoffNeedInSerializer()
    owner = HandoffOwnerInSerializer()
    consent = HandoffConsentInSerializer()
    actor_crm_user_id = serializers.IntegerField(required=False, allow_null=True, min_value=1, default=None)
    create_request = serializers.BooleanField()
    invite = HandoffInviteInSerializer()


class ClientRequestNeedInSerializer(serializers.Serializer):
    summary = serializers.CharField(max_length=5000)
    product_interest = serializers.ListField(child=serializers.CharField(), required=False, default=list)


class ContactDecisionSerializer(serializers.Serializer):
    """`ContactDecision`: явное решение менеджера о контакте заявки (CRM-DECISION)."""

    kind = serializers.ChoiceField(choices=["existing", "new_person"])
    erp_contact_id = serializers.IntegerField(required=False, allow_null=True, default=None)


class ClientRequestInSerializer(serializers.Serializer):
    """`ClientRequestIn` шва 0.9.0: «Создать заявку» CRM для переданного клиента (CRM-03, W16-D1-2)."""

    crm_request_id = serializers.IntegerField(min_value=1)
    crm_lead_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    contact = ContactInSerializer(required=False, allow_null=True, default=None)
    contact_decision = ContactDecisionSerializer(required=False, allow_null=True, default=None)
    need = ClientRequestNeedInSerializer()
    owner = HandoffOwnerInSerializer()
    urgency = serializers.ChoiceField(choices=["normal", "urgent"])
    letter_file_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    process = serializers.ChoiceField(choices=["v3"])


class PartnerApplicationInSerializer(serializers.Serializer):
    """`PartnerApplicationIn`: «Партнёр» из карточки лида CRM (ЛП-1) — заявка кандидата в очередь снабжения."""

    crm_lead_id = serializers.IntegerField(min_value=1)
    lead_number = serializers.CharField(max_length=32)
    company_name = serializers.CharField(max_length=255)
    country = serializers.CharField(max_length=2, required=False, default="UZ")
    inn = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    kind = serializers.ChoiceField(
        choices=["manufacturer", "supplier", "principal", "other"], required=False, default="supplier"
    )
    categories_description = serializers.CharField(max_length=4000)
    contact_name = serializers.CharField(max_length=255)
    email = serializers.EmailField(
        max_length=254,
        allow_blank=True,
        required=False,
        default="",
        help_text="ПК-1: необязательна — хватает телефона или Telegram лида; приглашение в Кабинет уйдёт, когда почта появится.",
    )
    phone = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    language = serializers.ChoiceField(choices=["ru", "uz", "en"], required=False, default="ru")


class PartnerApplicationOutSerializer(serializers.Serializer):
    erp_application_id = serializers.IntegerField()
    status = serializers.CharField()
    created = serializers.BooleanField()


class ClientRequestOutSerializer(serializers.Serializer):
    erp_company_id = serializers.IntegerField()
    erp_request_id = serializers.IntegerField()
    number = serializers.CharField()


class HandoffResponseInviteSerializer(serializers.Serializer):
    sent_via = serializers.ListField(child=serializers.ChoiceField(choices=["telegram", "email"]))
    cabinet_url = serializers.URLField()
    error = serializers.CharField(allow_null=True, required=False)
    # B-MAIL-1: ключ письма-приглашения в почте CRM — CRM берёт по нему итог доставки из своего журнала.
    email_request_key = serializers.CharField(allow_null=True, required=False)


class InviteRequestSerializer(serializers.Serializer):
    """`POST /clients/{crm_client_id}/invite`: повторное приглашение контакта выбранным каналом (0.8.0)."""

    channel = serializers.ChoiceField(choices=["email", "telegram", "both"])
    crm_contact_id = serializers.IntegerField(required=False, allow_null=True, default=None)


class InviteRevokeRequestSerializer(serializers.Serializer):
    """`POST /clients/{crm_client_id}/invite/revoke`: отозвать неиспользованное приглашение контакта."""

    crm_contact_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    # Кто отозвал в CRM — в журнал действий ERP (текст, не учётная запись)
    requested_by = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")
    # Гасятся только ссылки, выпущенные не позже этого момента: приглашение, отправленное параллельно (повтор другим менеджером), не
    # страдает от отзыва более старой записи
    issued_before = serializers.DateTimeField(required=False, allow_null=True, default=None)


class InviteRevokeResponseSerializer(serializers.Serializer):
    revoked = serializers.IntegerField(min_value=1)


class InviteResponseSerializer(serializers.Serializer):
    sent_via = serializers.ListField(child=serializers.ChoiceField(choices=["telegram", "email"]))
    cabinet_url = serializers.URLField()
    error = serializers.CharField(allow_null=True, required=False)
    # B-MAIL-1: ключ письма-приглашения в почте CRM — CRM берёт по нему итог доставки из своего журнала.
    email_request_key = serializers.CharField(allow_null=True, required=False)


class HandoffResponseSerializer(serializers.Serializer):
    erp_company_id = serializers.IntegerField()
    erp_request_id = serializers.IntegerField(allow_null=True)
    invite = HandoffResponseInviteSerializer()


class DealListItemSerializer(serializers.Serializer):
    erp_deal_id = serializers.IntegerField()
    number = serializers.CharField()
    title = serializers.CharField()
    stage = serializers.ChoiceField(choices=list(stages.DEAL_STAGES))
    amount = serializers.CharField(allow_null=True)
    currency = serializers.CharField()
    next_step = serializers.CharField(allow_null=True, required=False)
    updated_at = serializers.DateTimeField()


class QuoteSummarySerializer(serializers.Serializer):
    erp_quote_id = serializers.IntegerField()
    version = serializers.IntegerField(min_value=1)
    status = serializers.ChoiceField(choices=["draft", "approval", "sent", "viewed", "accepted", "rejected", "expired"])
    public_url = serializers.URLField(allow_null=True, required=False)
    valid_until = serializers.DateField(allow_null=True, required=False)
    total = MoneySerializer(required=False)


class ContractSummarySerializer(serializers.Serializer):
    erp_contract_id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(
        choices=["draft", "sent", "signed_by_client", "signed_by_company", "signed", "cancelled"]
    )
    signed_at = serializers.DateTimeField(allow_null=True, required=False)


class InvoiceSummarySerializer(serializers.Serializer):
    erp_invoice_id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=["issued", "partially_paid", "paid", "overdue", "cancelled"])
    total = MoneySerializer()
    paid = MoneySerializer(required=False)
    due_date = serializers.DateField()


class DeliveryLineSerializer(serializers.Serializer):
    erp_deal_id = serializers.IntegerField()
    line_no = serializers.IntegerField(min_value=1)
    title = serializers.CharField()
    quantity = serializers.CharField(allow_null=True, required=False)
    unit = serializers.CharField(allow_null=True, required=False)
    status = serializers.ChoiceField(choices=[choice.value for choice in DeliveryLineStatus])
    eta = serializers.DateField(allow_null=True, required=False)
    tracking = serializers.CharField(allow_null=True, required=False)
    accepted_at = serializers.DateTimeField(allow_null=True, required=False)
    remark = serializers.CharField(allow_null=True, required=False)


class ActSummarySerializer(serializers.Serializer):
    erp_act_id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=["issued", "accepted", "returned"])
    issued_at = serializers.DateTimeField()


class DocumentSerializer(serializers.Serializer):
    erp_document_id = serializers.IntegerField()
    erp_deal_id = serializers.IntegerField(allow_null=True)
    kind = serializers.ChoiceField(choices=["quote", "contract", "invoice", "act", "waybill", "receipt", "other"])
    number = serializers.CharField()
    date = serializers.DateField()
    title = serializers.CharField()
    status = serializers.CharField()


class CompanySummarySerializer(serializers.Serializer):
    erp_company_id = serializers.IntegerField()
    crm_client_id = serializers.IntegerField()
    name = serializers.CharField()
    open_deals = DealListItemSerializer(many=True)
    last_document = DocumentSerializer(allow_null=True)
    receivables = MoneySerializer()
    receivables_by_currency = MoneySerializer(many=True)
    next_delivery = DeliveryLineSerializer(allow_null=True)


class DealSerializer(DealListItemSerializer):
    erp_company_id = serializers.IntegerField()
    crm_client_id = serializers.IntegerField()
    quotes = QuoteSummarySerializer(many=True)
    contracts = ContractSummarySerializer(many=True)
    invoices = InvoiceSummarySerializer(many=True)
    deliveries = DeliveryLineSerializer(many=True)
    acts = ActSummarySerializer(many=True)


class DocumentLinkSerializer(serializers.Serializer):
    url = serializers.URLField()
    expires_at = serializers.DateTimeField()
    file_name = serializers.CharField()
    content_type = serializers.CharField()
    size_bytes = serializers.IntegerField(min_value=0, required=False)


class CatalogManufacturerSerializer(serializers.Serializer):
    name = serializers.CharField()
    country = serializers.CharField(allow_null=True)


class CatalogItemSerializer(serializers.Serializer):
    erp_product_id = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=["goods", "service"])
    name = serializers.CharField()
    description = serializers.CharField(required=False, allow_blank=True, default="")
    unit = serializers.CharField()
    price = MoneySerializer(allow_null=True, required=False)
    availability = serializers.ChoiceField(
        choices=["in_stock", "on_order", "expected"], allow_null=True, required=False
    )
    lead_time_days = serializers.IntegerField(allow_null=True, required=False)
    manufacturer = CatalogManufacturerSerializer(allow_null=True, required=False)
    manufacturer_part_number = serializers.CharField(allow_null=True, required=False)
    country_of_origin = serializers.CharField(allow_null=True, required=False)


class ProvisionUserRequestSerializer(serializers.Serializer):
    crm_user_id = serializers.IntegerField()
    email = serializers.EmailField()
    name = serializers.CharField()
    role = serializers.ChoiceField(choices=["admin", "backoffice"])
    # Только коды каталога прав ERP (`ErpPermission` контракта): чужой код — 422, а не молча сохранённая «роль» (S-11).
    permissions = serializers.ListField(child=serializers.ChoiceField(choices=Permission.values))
    # Системные роли бэк-офиса из CRM (`SystemRoleCode`, FIX-63): поля нет — роли не трогаем (старый CRM), чужой код — 422.
    role_codes = serializers.ListField(
        child=serializers.ChoiceField(choices=BackofficeRoleCode.values), required=False, allow_empty=True
    )
    is_active = serializers.BooleanField(default=True, required=False)
    # ТЕСТ-2: «Показывать тестовые» из профиля CRM; поля нет — не трогаем (старый CRM)
    show_test = serializers.BooleanField(required=False)
    is_service = serializers.BooleanField(required=False)  # RESP-2: служебная запись CRM
    # RESP-3: суперпользователь ERP для настроек при `role=backoffice`; поля нет — по `role == "admin"` (старый CRM)
    superuser = serializers.BooleanField(required=False)
    # Должность сотрудника ведёт CRM («Сотрудники»): код из справочника (`StaffPosition`) и русское название как снимок.
    # Полей нет — прежние значения не меняются (старый CRM); `null` / пустая строка — должность снята.
    position_code = serializers.CharField(required=False, allow_null=True, allow_blank=True, max_length=50)
    position = serializers.CharField(required=False, allow_null=True, allow_blank=True, max_length=120)


class ProvisionUserResponseSerializer(serializers.Serializer):
    erp_user_id = serializers.IntegerField()
    crm_user_id = serializers.IntegerField()


class AiUsageRowSerializer(serializers.Serializer):
    date = serializers.DateField()
    system = serializers.CharField(default="erp")
    feature = serializers.CharField()
    model = serializers.CharField()
    calls = serializers.IntegerField(min_value=0)
    input_tokens = serializers.IntegerField(min_value=0, required=False, default=0)
    output_tokens = serializers.IntegerField(min_value=0, required=False, default=0)
    cost_usd = serializers.CharField()


class ExternalServiceSerializer(serializers.Serializer):
    """`ExternalService` контракта (M3-ERP-06): состояние внешнего сервиса ERP."""

    code = serializers.ChoiceField(
        choices=["cbu_rates", "customs_tariff", "cbu_banks", "mail", "litellm", "s3", "sentry"]
    )
    status = serializers.ChoiceField(choices=["ok", "degraded", "fail", "unknown", "disabled"])
    enabled = serializers.BooleanField()
    switchable = serializers.BooleanField()
    last_success_at = serializers.DateTimeField(allow_null=True)
    last_error_at = serializers.DateTimeField(allow_null=True)
    last_error = serializers.CharField(allow_null=True, max_length=200)
    ok_24h = serializers.IntegerField(min_value=0)
    errors_24h = serializers.IntegerField(min_value=0)


class ExternalSwitchInSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    reason = serializers.CharField(required=False, allow_null=True, allow_blank=True, max_length=200)


class ExternalSwitchStateSerializer(serializers.Serializer):
    code = serializers.CharField()
    enabled = serializers.BooleanField()
    changed_at = serializers.DateTimeField()


class CloseReasonNamesSerializer(serializers.Serializer):
    ru = serializers.CharField(allow_blank=True)
    uz = serializers.CharField(allow_blank=True)
    en = serializers.CharField(allow_blank=True)


class CloseReasonSerializer(serializers.Serializer):
    """Значение справочника причин закрытия (REF-08): CRM хранит `code`, подписи берёт отсюда."""

    code = serializers.CharField()
    name = CloseReasonNamesSerializer()
    sort_order = serializers.IntegerField()
    is_active = serializers.BooleanField()
    applies_to_request = serializers.BooleanField()
    applies_to_lead = serializers.BooleanField()
    requires_comment = serializers.BooleanField()


class StaffPositionSerializer(serializers.Serializer):
    """Должность сотрудника (PTY-15): CRM хранит `code`, названия берёт отсюда."""

    code = serializers.CharField()
    name = CloseReasonNamesSerializer()
    sort_order = serializers.IntegerField()
    is_active = serializers.BooleanField()


class HealthSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["ok", "degraded"])
    version = serializers.CharField()
    migrations_applied = serializers.BooleanField()
    queue_alive = serializers.BooleanField()
    checked_at = serializers.DateTimeField()
    externals = ExternalServiceSerializer(many=True, required=False)


class PairingSecretField(serializers.CharField):
    """Секрет, который сгенерировала CRM: 32–512 символов URL-безопасного алфавита (контракт `PairingSecret`)."""

    def __init__(self, **kwargs):
        super().__init__(min_length=32, max_length=512, trim_whitespace=False, write_only=True, **kwargs)
        self.validators.append(RegexValidator(r"^[A-Za-z0-9_\-]+$"))


class PairingRequestSerializer(serializers.Serializer):
    """Тело `POST /pairing/accept` и `POST /pairing/rotate`: тройка секретов (M3-ERP-05)."""

    crm_to_erp_token = PairingSecretField()
    erp_to_crm_token = PairingSecretField()
    webhook_secret = PairingSecretField()

    def to_internal_value(self, data):
        # Лишние поля контракт не допускает (`additionalProperties: false`) — 422, а не молчаливое отбрасывание.
        extra = set(getattr(data, "keys", lambda: [])()) - set(self.fields)
        if extra:
            raise serializers.ValidationError("VALIDATION_ERROR")
        return super().to_internal_value(data)


class PairingAcceptedSerializer(serializers.Serializer):
    paired = serializers.BooleanField()
    paired_at = serializers.DateTimeField()
    erp_version = serializers.CharField()


class PairingRotatedSerializer(serializers.Serializer):
    rotated = serializers.BooleanField()
    rotated_at = serializers.DateTimeField()
    previous_token_valid_until = serializers.DateTimeField()
