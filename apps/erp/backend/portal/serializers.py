"""Portal API Serializers: строго по контракту packages/contracts/openapi/erp-portal.yaml."""

import re
from decimal import Decimal
from typing import Optional

from django.utils import timezone
from django.utils.functional import cached_property
from documents.models.documents import BaseRole
from drf_spectacular.utils import extend_schema_field
from parties.models import Company, CompanyRelationship, Contact, RelationshipStatus
from portal import projections
from portal.models import PortalSecurityEvent, PortalSession
from portal.services import act_scan
from portal.services import documents as portal_documents
from rest_framework import serializers

from catalog.item_ref import ItemRefSerializer, item_ref

#: Лимиты контракта (`erp-portal.yaml`): `ClientRequestCreate.summary` и `Reason.reason`.
SUMMARY_MAX_LENGTH = 5000
REASON_MAX_LENGTH = 2000
#: `QuoteCommentCreate.text` и `PaymentProofCreate.comment` (последнее — длина `PaymentConfirmation.note`).
COMMENT_MAX_LENGTH = 2000
PROOF_COMMENT_MAX_LENGTH = 500
#: Длина ИНН компании: длиннее — нельзя завести компанию (FX-1).
COMPANY_INN_MAX_LENGTH = Company._meta.get_field("inn").max_length

_DATETIME = serializers.DateTimeField()


def iso(value) -> str:
    """Дата-время в формате ответов DRF (ISO 8601 с часовым поясом)."""
    return _DATETIME.to_representation(value)


class MoneySerializer(serializers.Serializer):
    amount = serializers.CharField()
    currency = serializers.CharField()


class TeamMemberSerializer(serializers.ModelSerializer):
    has_telegram = serializers.BooleanField(read_only=True)
    preferred_channel = serializers.CharField(default="both")

    class Meta:
        model = Contact
        fields = [
            "id",
            "name",
            "email",
            "phone",
            "has_telegram",
            "language",
            "preferred_channel",
            "can_act",
            "is_primary",
            "is_admin",
            "invited_at",
            "last_login_at",
        ]

    def to_representation(self, contact):
        data = super().to_representation(contact)
        # Контракт: `email` и `phone` — строка или null; пустая строка не e-mail и не телефон.
        data["email"] = projections.blank_to_none(data["email"])
        data["phone"] = projections.blank_to_none(data["phone"])
        return data


class BankAccountInputSerializer(serializers.Serializer):
    """Счёт по ISO 20022 (ADR-0029): формат номера и кодов проверяет `parties.banking` после этой формы."""

    bank_country = serializers.CharField(max_length=2, help_text="Страна банка, ISO 3166-1 alpha-2")
    currency = serializers.CharField(max_length=3, help_text="Валюта счёта, ISO 4217")
    holder_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    holder_name_latin = serializers.CharField(max_length=140, required=False, allow_blank=True)
    account = serializers.CharField(max_length=50, help_text="IBAN или номер счёта")
    mfo = serializers.CharField(max_length=15, required=False, allow_blank=True, help_text="Код банка в стране (МФО)")
    swift = serializers.CharField(max_length=11, required=False, allow_blank=True)
    bank_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    bank_address = serializers.CharField(max_length=255, required=False, allow_blank=True)
    intermediary_swift = serializers.CharField(max_length=11, required=False, allow_blank=True)
    intermediary_account = serializers.CharField(max_length=50, required=False, allow_blank=True)


class BankAccountSerializer(serializers.Serializer):
    """Действующий счёт компании для кабинета: номер полностью — это реквизиты самой компании."""

    id = serializers.IntegerField()
    bank_country = serializers.SerializerMethodField()
    currency = serializers.CharField(source="currency.code")
    holder_name = serializers.CharField()
    holder_name_latin = serializers.CharField()
    account = serializers.CharField()
    mfo = serializers.CharField()
    swift = serializers.CharField()
    bank_name = serializers.CharField()
    bank_address = serializers.CharField()
    intermediary_swift = serializers.CharField()
    intermediary_account = serializers.CharField()
    is_default = serializers.BooleanField()

    def get_bank_country(self, row) -> str:
        return getattr(row.bank_country, "code", "") or ""


class CompanySerializer(serializers.ModelSerializer):
    bank_details = serializers.CharField(source="formatted_bank_details", read_only=True)
    bank_accounts = serializers.SerializerMethodField()
    country = serializers.SerializerMethodField()
    registration_number = serializers.CharField(read_only=True)
    relationship_status = serializers.SerializerMethodField()
    relationships = serializers.SerializerMethodField()
    logo_version = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = [
            "id",
            "name",
            "inn",
            "registration_number",
            "country",
            "legal_address",
            "bank_details",
            "bank_accounts",
            "language",
            "relationship_status",
            "relationships",
            "logo_version",
        ]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_logo_version(self, company):
        if isinstance(company, dict):
            return None
        from parties import pictures

        return pictures.version(company.logo)

    @extend_schema_field(BankAccountSerializer(many=True))
    def get_bank_accounts(self, company):
        if isinstance(company, dict):
            return []
        rows = company.bank_accounts.filter(is_active=True).select_related("currency", "bank_country")
        return BankAccountSerializer(rows.order_by("-is_default", "order", "id"), many=True).data

    def get_country(self, company):
        if isinstance(company, dict):
            c = company.get("country")
            if not c:
                return None
            if isinstance(c, dict):
                return c
            return {"code": getattr(c, "code", str(c)), "name": getattr(c, "name", "")}
        country = getattr(company, "country", None)
        if not country:
            return None
        return {
            "code": country.code,
            "name": country.name,
        }

    def get_relationship_status(self, company):
        if isinstance(company, dict):
            status = company.get("relationship_status")
            if status:
                return status
            rels = company.get("relationships") or []
            if rels and isinstance(rels[0], dict) and "status" in rels[0]:
                return rels[0]["status"]
            return RelationshipStatus.ACTIVE.value
        rel = CompanyRelationship.objects.filter(company=company).order_by("-updated_at").first()
        if rel:
            return rel.status
        if not getattr(company, "is_active", True):
            return RelationshipStatus.TERMINATED.value
        return RelationshipStatus.ACTIVE.value

    def get_relationships(self, company):
        if isinstance(company, dict):
            rels = company.get("relationships")
            if rels is not None:
                return rels
            return [
                {
                    "role": "client",
                    "kind": None,
                    "status": company.get("relationship_status", RelationshipStatus.ACTIVE.value),
                    "contract_number": None,
                    "contract_date": None,
                    "activated_at": None,
                    "suspended_at": None,
                }
            ]
        rels = list(CompanyRelationship.objects.filter(company=company).order_by("role"))
        if rels:
            return [
                {
                    "role": r.role,
                    "kind": r.kind or None,
                    "status": r.status,
                    "contract_number": r.contract_number or None,
                    "contract_date": r.contract_date.isoformat() if r.contract_date else None,
                    "activated_at": r.activated_at.isoformat() if r.activated_at else None,
                    "suspended_at": r.suspended_at.isoformat() if r.suspended_at else None,
                }
                for r in rels
            ]
        status = (
            RelationshipStatus.ACTIVE.value
            if getattr(company, "is_active", True)
            else RelationshipStatus.TERMINATED.value
        )
        return [
            {
                "role": "client",
                "kind": None,
                "status": status,
                "contract_number": None,
                "contract_date": None,
                "activated_at": None,
                "suspended_at": None,
            }
        ]


class CompanyUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=300, required=False)
    inn = serializers.CharField(max_length=20, required=False, allow_blank=True)
    registration_number = serializers.CharField(max_length=50, required=False, allow_blank=True)
    country_code = serializers.CharField(max_length=2, required=False, allow_blank=True)
    legal_address = serializers.CharField(max_length=500, required=False, allow_blank=True)
    bank_account = BankAccountInputSerializer(required=False)
    language = serializers.ChoiceField(choices=["ru", "uz", "en"], required=False)


class WhoCanPersonSerializer(serializers.Serializer):
    name = serializers.CharField()


class WhoCanManagerSerializer(serializers.Serializer):
    name = serializers.CharField()
    phone = serializers.CharField(allow_null=True)


class WhoCanSerializer(serializers.Serializer):
    holders = WhoCanPersonSerializer(many=True)  # коллеги с правом, которые входили в кабинет
    pending = WhoCanPersonSerializer(many=True)  # коллеги с правом, которые ещё не входили
    manager = WhoCanManagerSerializer(allow_null=True)  # менеджер у нас — только если назвать некого


class MeSerializer(serializers.Serializer):
    contact = TeamMemberSerializer()
    company = CompanySerializer()
    can_act = serializers.BooleanField()
    is_admin = serializers.BooleanField(default=False)
    auth_method = serializers.ChoiceField(choices=["telegram", "magic_link"])
    notifications_unread = serializers.IntegerField(min_value=0)
    roles = serializers.ListField(child=serializers.ChoiceField(choices=["client", "partner"]))
    modules = serializers.ListField(child=serializers.CharField())
    unread = serializers.IntegerField(min_value=0)  # непрочитанные ответы менеджера в чате кабинета (CHAT-1)
    legal_pending = serializers.BooleanField(default=False)  # ДВ-5: нужно принять действующую оферту или политику
    # WAY-2: коллеги с правом действовать (имена); у гостя по ссылке на документ ключа нет
    who_can = WhoCanSerializer(required=False)


class TelegramAuthSerializer(serializers.Serializer):
    init_data = serializers.CharField()


class MagicLinkRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class LoginCodeSerializer(serializers.Serializer):
    """`POST /auth/code` (B-MAIL-1): адрес и 6-значный код из письма; лишние поля — не по контракту."""

    email = serializers.EmailField()
    code = serializers.RegexField(r"^\d{6}$")

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": "VALIDATION_ERROR"})
        return super().to_internal_value(data)


class PortalSessionItemSerializer(serializers.ModelSerializer):
    is_current = serializers.SerializerMethodField()

    class Meta:
        model = PortalSession
        fields = [
            "id",
            "auth_method",
            "ip_address",
            "user_agent",
            "is_current",
            "created_at",
            "last_used_at",
        ]

    def get_is_current(self, obj) -> bool:
        current_session = self.context.get("current_session")
        return bool(current_session and obj.pk == current_session.pk)


class PortalSecurityEventSerializer(serializers.ModelSerializer):
    #: ДВ-6: сеанс входа с нового устройства ещё действует — администратор может его завершить
    can_end_session = serializers.SerializerMethodField()

    class Meta:
        model = PortalSecurityEvent
        fields = [
            "id",
            "event_type",
            "created_at",
            "actor_name",
            "actor_email",
            "ip_address",
            "user_agent",
            "target_name",
            "details",
            "can_end_session",
        ]

    def get_can_end_session(self, event) -> bool:
        return event.event_type == PortalSecurityEvent.EventType.LOGIN_NEW_DEVICE and event.session_id is not None


class MagicLinkTokenSerializer(serializers.Serializer):
    """`POST /auth/magic`: токен из фрагмента ссылки (`minLength 16`, `maxLength 512` по контракту)."""

    token = serializers.CharField(min_length=16, max_length=512, trim_whitespace=False)

    def to_internal_value(self, data):
        # Контракт: `additionalProperties: false` — лишнее поле не принимается молча.
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": "VALIDATION_ERROR"})
        # DRF молча превращает число в строку; контракт требует именно строку.
        if isinstance(data, dict) and "token" in data and not isinstance(data["token"], str):
            raise serializers.ValidationError({"token": "NOT_A_STRING"})
        return super().to_internal_value(data)


class TeamInviteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    language = serializers.ChoiceField(choices=["ru", "uz", "en"], default="ru")
    can_act = serializers.BooleanField(default=False)
    is_admin = serializers.BooleanField(default=False)
    # Контракт: `channels` обязателен, `minItems: 1`, значения `email|telegram`; доставляется только email —
    # `telegram` отвечает 422 `INVALID_CHANNEL` (FIX-23), проверка в `portal.services.invitation.invite_team_member`.
    channels = serializers.ListField(child=serializers.ChoiceField(choices=["email", "telegram"]), allow_empty=False)


class TeamMemberUpdateSerializer(serializers.Serializer):
    can_act = serializers.BooleanField(required=False)
    is_admin = serializers.BooleanField(required=False)

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": "VALIDATION_ERROR"})
        return super().to_internal_value(data)


class StrictCharField(serializers.CharField):
    """Строка по контракту: число, булево и список не превращаются в текст молча (DRF по умолчанию делает именно так)."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


#: Количество строки запроса: ровно то, что помещается в `PortalRequestLine.quantity` (12 знаков, три после точки).
_QUANTITY_PATTERN = re.compile(r"\d{1,9}(\.\d{1,3})?", flags=re.ASCII)


class DecimalStringField(serializers.Field):
    """`quantity` контракта: десятичная строка (`"150"`, `"0.5"`) или `null`.

    Всё остальное — 422, а не молчаливая подстановка: пустая строка, экспонента, запятая, `NaN`, ноль и минус,
    число вместо строки и значение, которое пришлось бы округлять или которое не влезает в поле базы.
    """

    default_error_messages = {"invalid": "NOT_A_DECIMAL_STRING"}

    def to_internal_value(self, data):
        if not isinstance(data, str) or not _QUANTITY_PATTERN.fullmatch(data):
            self.fail("invalid")
        value = Decimal(data)
        if value <= 0:
            self.fail("invalid")
        return value

    def to_representation(self, value):
        return format_quantity(value)


def format_quantity(value) -> Optional[str]:
    """Десятичная строка количества без хвостовых нулей хранилища: `150.000` → `"150"`, `0.500` → `"0.5"`."""
    if value is None:
        return None
    return format(Decimal(value).normalize(), "f")


class RequestLineInSerializer(serializers.Serializer):
    text = StrictCharField(min_length=1, max_length=1000)
    quantity = DecimalStringField(required=False, allow_null=True)
    unit = StrictCharField(required=False, allow_null=True, allow_blank=True, max_length=50)


class AttachmentRefSerializer(serializers.Serializer):
    upload_id = StrictCharField(max_length=64)
    name = StrictCharField(max_length=255)


class ClientRequestCreateSerializer(serializers.Serializer):
    summary = StrictCharField(min_length=1, max_length=SUMMARY_MAX_LENGTH)
    lines = RequestLineInSerializer(many=True, required=False, allow_empty=True, default=list)
    attachments = AttachmentRefSerializer(many=True, required=False, default=list)


class DealRefSerializer(serializers.Serializer):
    """`DealRef` контракта: сделка глазами клиента (Q-16) — номер и название вместо внутреннего id."""

    id = serializers.IntegerField(read_only=True)
    number = serializers.SerializerMethodField()
    stage = serializers.SerializerMethodField()
    title = serializers.SerializerMethodField()

    def get_number(self, deal) -> str:
        return projections.deal_number(deal)

    @extend_schema_field(serializers.ChoiceField(choices=["request", "project"]))
    def get_stage(self, deal) -> str:
        return projections.deal_stage(deal)

    def get_title(self, deal) -> Optional[str]:
        return projections.blank_to_none(deal.title)


class RequestLineSerializer(serializers.Serializer):
    text = serializers.CharField(read_only=True)
    quantity = serializers.SerializerMethodField()
    unit = serializers.SerializerMethodField()

    def get_quantity(self, line) -> Optional[str]:
        return format_quantity(line.quantity)

    def get_unit(self, line) -> Optional[str]:
        return projections.blank_to_none(line.unit)


class ClientRequestSerializer(serializers.Serializer):
    """`ClientRequest`: на входе `Deal` (с prefetch `stage`, `quotes__status`, `portal_lines`, `portal_uploads`)."""

    id = serializers.IntegerField(read_only=True)
    number = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    outcome = serializers.SerializerMethodField()
    summary = serializers.SerializerMethodField()
    source = serializers.SerializerMethodField()
    deal = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField(read_only=True)
    lines = RequestLineSerializer(source="portal_lines", many=True, read_only=True)
    attachments = serializers.SerializerMethodField()
    manager_name = serializers.SerializerMethodField()

    def get_number(self, deal) -> str:
        return projections.request_number(deal)

    @cached_property
    def _employee_ids(self) -> set[int]:
        """Working Platform employees (RESP-2), read once for the whole list: the list has no pages."""
        from crm.services.zone_access import platform_employees

        return set(platform_employees().values_list("pk", flat=True))

    def get_manager_name(self, deal) -> Optional[str]:
        """Кто ведёт заявку: ответственный по сделке, иначе менеджер; `None` — ещё не назначен."""
        for user in (deal.assigned_to, deal.manager):
            if user is not None and user.pk in self._employee_ids:  # the client never sees a service or disabled record
                name = (user.get_full_name() or user.email or "").strip()
                if name:
                    return name
        return None

    def get_status(self, deal) -> str:
        return projections.request_status(deal)

    def get_outcome(self, deal) -> Optional[str]:
        return projections.request_outcome(deal)

    def get_summary(self, deal) -> str:
        summary = getattr(deal, "portal_summary", None)  # полный текст клиента (до 5000); у чужих путей — название
        return summary.text if summary else deal.title or f"Запрос #{deal.pk}"

    def get_source(self, deal) -> str:
        return projections.request_source(deal)

    def _became_deal(self, deal) -> bool:
        # Запрос, по которому ещё ничего не произошло, — не сделка (Q-16): `deal` пуст.
        return projections.request_status(deal) != "new"

    def get_deal(self, deal) -> Optional[dict]:
        return DealRefSerializer(deal).data if self._became_deal(deal) else None

    def get_attachments(self, deal) -> list:
        return [{"upload_id": str(upload.upload_id), "name": upload.name} for upload in deal.portal_uploads.all()]


class DealLinkedSerializer(serializers.Serializer):
    """Общее: `deal: DealRef` (устаревший `deal_id` снят в контракте 0.3.0, FIX-25)."""

    deal = DealRefSerializer(read_only=True)


class QuoteListItemSerializer(DealLinkedSerializer):
    id = serializers.IntegerField(read_only=True)
    number = serializers.SerializerMethodField()
    version = serializers.IntegerField(read_only=True)
    status = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    valid_until = serializers.DateField(read_only=True, allow_null=True)
    sent_at = serializers.SerializerMethodField()
    replaced_by = serializers.SerializerMethodField()

    def get_number(self, quote) -> str:
        return projections.quote_number(quote)

    def get_status(self, quote) -> str:
        return projections.portal_quote_status(quote)

    def get_replaced_by(self, quote) -> Optional[dict]:
        """Версия, что заменила эту (`superseded`): куда вести клиента со старой страницы."""
        if projections.portal_quote_status(quote) != "superseded":
            return None
        newer = projections.replacement_of(quote)
        return {"id": newer.pk, "version": newer.version} if newer is not None else None

    def get_total(self, quote) -> dict:
        return projections.money(quote.total_incl_vat, projections.currency_code(quote.quote_currency))

    def get_sent_at(self, quote) -> str:
        return iso(projections.quote_sent_at(quote))


class QuantityTextField(serializers.CharField):
    """Количество портального контракта (`string`): без хвостовых нулей хранилища — «150», «12.5» (ADR-0027 п. 9)."""

    def to_representation(self, value):
        return format_quantity(value) if value not in (None, "") else None


class QuoteLineSerializer(serializers.Serializer):
    line_no = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=["item", "section", "note", "stage"])
    title = serializers.CharField(allow_blank=True)
    description = serializers.CharField(allow_blank=True)
    quantity = QuantityTextField(allow_null=True)
    unit = serializers.CharField(allow_null=True)
    unit_price = serializers.DictField(allow_null=True)
    total = serializers.DictField(allow_null=True)
    promised_date = serializers.DateField(allow_null=True)
    lead_time_days = serializers.IntegerField(allow_null=True, help_text="Срок поставки строки, дней — как в PDF")
    lead_pending = serializers.BooleanField(
        default=False, help_text="Срок строки уточняется — как в PDF («уточняется»); срока в днях тогда нет"
    )
    item = ItemRefSerializer(allow_null=True, required=False, help_text="Позиция каталога строки (ЕД-4)")


class QuoteSerializer(QuoteListItemSerializer):
    lines = serializers.SerializerMethodField()
    public_url = serializers.SerializerMethodField()
    pdf_document_id = serializers.SerializerMethodField()
    rejected_reason = serializers.SerializerMethodField()
    comments = serializers.SerializerMethodField()
    subtotal = serializers.SerializerMethodField()
    vat = serializers.SerializerMethodField()
    payment_terms = serializers.SerializerMethodField()
    delivery_days = serializers.SerializerMethodField()
    delivery_note = serializers.SerializerMethodField()
    previous_version = serializers.SerializerMethodField()

    def get_previous_version(self, quote) -> Optional[dict]:
        """Отозванная нами версия, которую заменила эта: клиент открывает её на чтение («Версия N — заменена»)."""
        previous = projections.previous_listed_version(quote)
        return {"id": previous.pk, "version": previous.version} if previous is not None else None

    def get_payment_terms(self, quote) -> Optional[str]:
        return quote.payment_terms or None

    def get_delivery_days(self, quote) -> Optional[int]:
        # Same rule as the PDF: the quote-level term, else the longest required line; 0 means «not set».
        return quote.effective_delivery_lead_time_days or None

    def get_delivery_note(self, quote) -> Optional[str]:
        return quote.delivery_note or None

    def get_subtotal(self, quote) -> dict:
        return projections.quote_subtotal(quote)

    def get_vat(self, quote) -> dict:
        return projections.quote_vat(quote)

    def get_lines(self, quote) -> list:
        return QuoteLineSerializer(projections.quote_lines(quote), many=True).data

    def get_public_url(self, quote) -> Optional[str]:
        return projections.quote_public_url(quote)

    def get_pdf_document_id(self, quote) -> Optional[int]:
        return portal_documents.document_id_for("quote", quote)  # null, пока КП не отправлено (QUESTIONS Q-FIX21-1)

    def get_rejected_reason(self, quote) -> Optional[str]:
        return projections.quote_rejected_reason(quote)

    def get_comments(self, quote) -> list:
        return QuoteCommentSerializer(
            quote.client_comments.select_related("author_contact", "author_user"), many=True
        ).data


class QuoteCommentSerializer(serializers.Serializer):
    """`QuoteComment`: автор — `client` (контакт клиента) или `manager` (сотрудник продавца)."""

    id = serializers.IntegerField(read_only=True)
    author = serializers.SerializerMethodField()
    author_name = serializers.SerializerMethodField()
    text = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)

    def get_author(self, comment) -> str:
        return "manager" if comment.author_user_id else "client"

    def get_author_name(self, comment) -> Optional[str]:
        if comment.author_user_id:
            user = comment.author_user
            return projections.blank_to_none(user.get_full_name() or "")
        return projections.blank_to_none(comment.author_contact.name if comment.author_contact_id else "")


class QuoteCommentCreateSerializer(serializers.Serializer):
    """`QuoteCommentCreate`: текст 1…2000 знаков, лишних ключей нет."""

    text = StrictCharField(max_length=COMMENT_MAX_LENGTH, allow_blank=True, trim_whitespace=True)

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError("VALIDATION_ERROR")
        return super().to_internal_value(data)


class QuoteAcceptSerializer(serializers.Serializer):
    """`POST /quotes/{id}/accept`: код из `request-code` (`minLength 4`, `maxLength 12` по контракту)."""

    code = serializers.CharField(min_length=4, max_length=12)


class AcceptanceCodeSentSerializer(serializers.Serializer):
    """`AcceptanceCodeSent`: куда ушёл код (замаскированно) и сколько он действует."""

    channel = serializers.ChoiceField(choices=["telegram", "email"])
    sent_to = serializers.CharField()
    expires_in = serializers.IntegerField(min_value=1)
    delivery = serializers.CharField(allow_null=True)


class CodeDeliverySerializer(serializers.Serializer):
    """`CodeDelivery` (0.10, FR-12): итог письма с кодом — в очереди почты, отправлено или не отправлено с причиной."""

    state = serializers.ChoiceField(choices=["queued", "sent", "failed"])
    reason = serializers.CharField(allow_null=True)


class ActAcceptSerializer(serializers.Serializer):
    """`ActAccept`: тело приёмки акта необязательно; `upload_id` — скан из `POST /uploads`; лишних ключей нет."""

    upload_id = serializers.CharField(required=False)

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError("VALIDATION_ERROR")
        if isinstance(data, dict) and "upload_id" in data and not isinstance(data["upload_id"], str):
            raise serializers.ValidationError({"upload_id": "NOT_A_STRING"})
        return super().to_internal_value(data)


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(min_length=1, max_length=REASON_MAX_LENGTH)


class ContractSerializer(DealLinkedSerializer):
    id = serializers.IntegerField(read_only=True)
    number = serializers.CharField(read_only=True)
    status = serializers.SerializerMethodField()
    signed_by_client_at = serializers.DateTimeField(source="client_signed_at", read_only=True, allow_null=True)
    signed_by_company_at = serializers.DateTimeField(source="manager_signed_at", read_only=True, allow_null=True)
    document_id = serializers.SerializerMethodField()
    term = serializers.SerializerMethodField()
    remark = serializers.SerializerMethodField()
    can_download_docx = serializers.SerializerMethodField()
    awaits_client_signature = serializers.SerializerMethodField()
    awaits_client_acceptance = serializers.SerializerMethodField()
    handover_contact = serializers.SerializerMethodField()

    def get_awaits_client_acceptance(self, contract) -> bool:
        return projections.contract_awaits_client_acceptance(contract)

    def get_awaits_client_signature(self, contract) -> bool:
        return projections.contract_awaits_client_signature(contract)

    def get_handover_contact(self, contract) -> Optional[dict]:
        from portal.services.client_manager import client_manager_card

        if not projections.contract_awaits_client_signature(contract):
            return None
        return client_manager_card(contract.deal.company)

    def get_remark(self, contract) -> Optional[dict]:
        """ДП-1: замечания клиента на согласовании или наш ответ на последние (`null` — замечаний нет или приняты)."""
        from crm.constants import ContractStatusCode

        if contract.status_code != ContractStatusCode.PENDING_CLIENT:
            return None
        remark = contract.remarks.first()  # новые первыми
        if remark is None or remark.resolution == "accepted":
            return None
        return {
            "state": "review" if not remark.resolution else "answered",
            "comment": remark.comment,
            "response": remark.response or None,
            "file_name": remark.file_name or None,
            "created_at": remark.created_at,
            "answered_at": remark.resolved_at,
        }

    def get_can_download_docx(self, contract) -> bool:
        from crm.constants import ContractStatusCode

        return contract.status_code == ContractStatusCode.PENDING_CLIENT

    def get_term(self, contract) -> Optional[dict]:
        """ДС-1: срок подписанного договора без внутренних полей (правило, шаблон, счётчики продлений)."""
        from crm.services import contract_term

        card = contract_term.term_card(contract)
        if card is None:
            return None
        today = timezone.localdate()
        can_decline = (
            card["renewal"] == "auto"
            and card["declined_by"] is None
            and card["last_notice_date"] is not None
            and today <= card["last_notice_date"]
            and self.context.get("can_act", True)
        )
        return {
            "state": card["state"],
            "valid_from": card["valid_from"].isoformat(),
            "valid_until": card["valid_until"].isoformat() if card["valid_until"] else None,
            "last_notice_date": card["last_notice_date"].isoformat() if card["last_notice_date"] else None,
            "declined_by": card["declined_by"],
            "can_decline": bool(can_decline),
            "can_restore": bool(
                card["declined_by"] == "client"
                and card["last_notice_date"] is not None
                and today <= card["last_notice_date"]
                and self.context.get("can_act", True)
            ),
        }

    def get_status(self, contract) -> str:
        return projections.contract_status(contract)

    def get_document_id(self, contract) -> Optional[int]:
        return portal_documents.document_id_for("contract", contract)  # id из `GET /documents`; null — документа нет


class InvoiceSerializer(DealLinkedSerializer):
    id = serializers.IntegerField(read_only=True)
    number = serializers.CharField(read_only=True)
    status = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    paid = serializers.SerializerMethodField()
    due_date = serializers.SerializerMethodField()
    document_id = serializers.SerializerMethodField()
    proofs = serializers.SerializerMethodField()

    def _days_by_seller(self) -> dict:
        # Общий на запрос кэш срока оплаты по продавцу: список счетов не ходит за настройками на каждый счёт.
        return self.context.setdefault("invoice_due_days_by_seller", {})

    def get_status(self, invoice) -> str:
        return projections.invoice_status(invoice, self._days_by_seller())

    def get_due_date(self, invoice) -> str:
        # Срок обязателен по контракту: из счёта либо по правилу выставления; счёт без срока клиенту не показывают.
        return projections.invoice_due_date(invoice, self._days_by_seller()).isoformat()

    def get_total(self, invoice) -> dict:
        return projections.money(invoice.total_incl_vat, projections.currency_code(invoice.currency))

    def get_paid(self, invoice) -> dict:
        return projections.money(invoice.amount_paid, projections.currency_code(invoice.currency))

    def get_document_id(self, invoice) -> Optional[int]:
        return portal_documents.document_id_for("invoice", invoice)

    def get_proofs(self, invoice) -> list:
        currency = projections.currency_code(invoice.currency)
        return PaymentProofSerializer(invoice.confirmations.all(), many=True, context={"currency": currency}).data


#: `PaymentProof.source` контракта ← `PaymentConfirmation.Source`.
PROOF_SOURCES = {"CABINET": "cabinet", "BOT": "bot", "EMAIL": "email", "MANUAL": "manager"}
#: `PaymentProofStatus` ← `PaymentConfirmation.Status`; отклонения в ERP пока нет (B-D24-7).
PROOF_STATUSES = {"PENDING": "pending", "CONFIRMED": "confirmed", "REJECTED": "rejected"}


class PaymentProofSerializer(serializers.Serializer):
    """`PaymentProof`: платёжка счёта глазами клиента. Заметку сотрудника (`note` платёжки не из кабинета) не отдаём."""

    id = serializers.IntegerField(read_only=True)
    status = serializers.SerializerMethodField()
    source = serializers.SerializerMethodField()
    file_name = serializers.SerializerMethodField()
    submitted_at = serializers.DateTimeField(source="received_at", read_only=True)
    paid_on = serializers.DateField(source="claimed_date", read_only=True, allow_null=True)
    amount = serializers.SerializerMethodField()
    comment = serializers.SerializerMethodField()
    confirmed_at = serializers.DateTimeField(read_only=True, allow_null=True)
    reject_reason = serializers.SerializerMethodField()

    def get_status(self, proof) -> str:
        return PROOF_STATUSES[proof.status]

    def get_source(self, proof) -> str:
        return PROOF_SOURCES[proof.source]

    def get_file_name(self, proof) -> str:
        return proof.original_name or "payment"

    def get_amount(self, proof) -> Optional[dict]:
        if proof.claimed_amount is None:
            return None
        return projections.money(proof.claimed_amount, self.context.get("currency"))

    def get_comment(self, proof) -> Optional[str]:
        return projections.blank_to_none(proof.note) if proof.source == "CABINET" else None

    def get_reject_reason(self, proof) -> Optional[str]:
        return None  # отклонения платёжки в ERP ещё нет (BACKLOG B-D24-7)


_AMOUNT_PATTERN = re.compile(r"\d{1,12}\.\d{2}", flags=re.ASCII)


class PaymentProofCreateSerializer(serializers.Serializer):
    """`PaymentProofCreate`: `upload_id` обязателен; дата не в будущем, сумма больше нуля, комментарий до 500 знаков."""

    upload_id = StrictCharField()
    paid_on = serializers.DateField(required=False, allow_null=True)
    amount = serializers.CharField(required=False, allow_null=True)
    comment = StrictCharField(required=False, allow_null=True, allow_blank=True, max_length=PROOF_COMMENT_MAX_LENGTH)

    def to_internal_value(self, data):
        if isinstance(data, dict) and set(data) - set(self.fields):
            raise serializers.ValidationError("VALIDATION_ERROR")
        return super().to_internal_value(data)

    def validate_paid_on(self, value):
        from django.utils import timezone

        if value is not None and value > timezone.localdate():
            raise serializers.ValidationError("VALIDATION_ERROR")
        return value

    def validate_amount(self, value):
        if value is None:
            return None
        if not isinstance(self.initial_data.get("amount"), str) or not _AMOUNT_PATTERN.fullmatch(value):
            raise serializers.ValidationError("VALIDATION_ERROR")
        amount = Decimal(value)
        if amount <= 0:
            raise serializers.ValidationError("VALIDATION_ERROR")
        return amount


class ActSerializer(DealLinkedSerializer):
    id = serializers.IntegerField(read_only=True)
    number = serializers.CharField(read_only=True)
    status = serializers.SerializerMethodField()
    issued_at = serializers.SerializerMethodField()
    returned_reason = serializers.SerializerMethodField()
    document_id = serializers.SerializerMethodField()
    scan_document_id = serializers.SerializerMethodField()

    def get_status(self, act) -> str:
        return projections.act_status(act)

    def get_issued_at(self, act) -> str:
        return iso(projections.act_issued_at(act))

    def get_returned_reason(self, act) -> Optional[str]:
        return projections.blank_to_none(act.rejection_reason) if projections.act_status(act) == "returned" else None

    def get_document_id(self, act) -> Optional[int]:
        return portal_documents.document_id_for("act", act)

    def get_scan_document_id(self, act) -> Optional[int]:
        return act_scan.scan_document_id(act)  # документ-скан приёмки; id — из `GET /documents` (Q-FIX23-3)


class DeliveryShipmentSerializer(serializers.Serializer):
    """Отгрузка строки глазами клиента: когда, сколько, чьей накладной."""

    shipped_at = serializers.DateTimeField()
    quantity = serializers.CharField()
    tracking = serializers.CharField(allow_null=True)
    carrier = serializers.CharField(allow_null=True)


class DeliveryLineSerializer(DealLinkedSerializer):
    """`DeliveryLine`: на входе `sales.DeliveryLine` (с `select_related("deal")`)."""

    id = serializers.IntegerField(read_only=True)
    line_no = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True, allow_blank=True)
    quantity = serializers.SerializerMethodField()
    unit = serializers.SerializerMethodField()
    status = serializers.CharField(read_only=True)
    eta = serializers.DateField(read_only=True, allow_null=True)
    tracking = serializers.SerializerMethodField()
    shipped_at = serializers.DateTimeField(read_only=True, allow_null=True)
    accepted_at = serializers.DateTimeField(read_only=True, allow_null=True)
    remark = serializers.SerializerMethodField()
    resolution = serializers.SerializerMethodField()
    resolution_note = serializers.SerializerMethodField()
    item = serializers.SerializerMethodField()
    shipped_quantity = serializers.SerializerMethodField()
    shipments = serializers.SerializerMethodField()

    def _shipments(self, line) -> list:
        """Отгрузки строки из `context["shipments"]` (`delivery_lines.shipments_by_item`, одной выборкой на список)."""
        return self.context.get("shipments", {}).get(line.quote_item_id, [])

    def get_shipped_quantity(self, line) -> Optional[str]:
        rows = self._shipments(line)
        return format_quantity(sum(row["quantity"] for row in rows)) if rows else None

    @extend_schema_field(DeliveryShipmentSerializer(many=True))
    def get_shipments(self, line):
        return [
            {
                "shipped_at": serializers.DateTimeField().to_representation(row["shipped_at"]),
                "quantity": format_quantity(row["quantity"]),
                "tracking": projections.blank_to_none(row["tracking"]),
                "carrier": projections.blank_to_none(row["carrier"]),
            }
            for row in self._shipments(line)
        ]

    @extend_schema_field(ItemRefSerializer(allow_null=True))
    def get_item(self, line):
        """Позиция строки заказа (ЕД-4). Список передаёт фото всех строк в `context["item_photos"]` одной выборкой."""
        product = line.quote_item.product if line.quote_item_id and line.quote_item.product_id else None
        return item_ref(product, self.context.get("item_photos")) if product is not None else None

    def get_quantity(self, line) -> Optional[str]:
        return format_quantity(line.quantity)

    def get_unit(self, line) -> Optional[str]:
        return projections.blank_to_none(line.unit)

    def get_tracking(self, line) -> Optional[str]:
        return projections.blank_to_none(line.tracking)

    def get_remark(self, line) -> Optional[str]:
        return projections.blank_to_none(line.remark)

    def get_resolution(self, line) -> Optional[str]:
        """Итог претензии, закрытой сотрудником: `accepted|replaced|returned|price_reduced`; претензии не было или открыта — `null`."""
        return projections.blank_to_none(line.resolution)

    def get_resolution_note(self, line) -> Optional[str]:
        return projections.blank_to_none(line.resolution_note)


class PortalDocumentSerializer(serializers.Serializer):
    """`Document`: на входе `PortalDocument` (`portal/services/documents.py`) — выпущенный документ клиента."""

    id = serializers.IntegerField(read_only=True)
    deal = serializers.SerializerMethodField()
    kind = serializers.CharField(read_only=True)
    number = serializers.CharField(read_only=True)
    date = serializers.DateField(read_only=True)
    title = serializers.CharField(read_only=True)
    file_name = serializers.CharField(read_only=True)
    size_bytes = serializers.SerializerMethodField()

    def get_deal(self, document) -> Optional[dict]:
        return DealRefSerializer(document.deal).data if document.deal is not None else None

    def get_size_bytes(self, document) -> int:
        return portal_documents.file_size(document)


class PortalLetterSerializer(serializers.Serializer):
    """`Letter` (ADR-0026): письмо компании — наше исходящее (ИСХ) или квитанция о её входящем (ВХ)."""

    id = serializers.IntegerField(read_only=True)
    direction = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    number = serializers.CharField(read_only=True)
    subject = serializers.CharField(read_only=True)
    date = serializers.DateField(read_only=True)
    deal = serializers.SerializerMethodField()
    reply_number = serializers.SerializerMethodField()
    has_file = serializers.SerializerMethodField()

    def get_deal(self, letter) -> Optional[dict]:
        return DealRefSerializer(letter.deal).data if letter.deal is not None else None

    def get_reply_number(self, letter) -> Optional[str]:
        if letter.direction == "out" and not getattr(letter, "reply_in_cabinet", False):
            return None
        return letter.reply_number or None

    def get_has_file(self, letter) -> bool:
        return letter.direction == "out" and letter.has_file


class AttributeItemSerializer(serializers.Serializer):
    name = serializers.CharField()
    value = serializers.CharField()


class CatalogCategorySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    count = serializers.IntegerField()


class CatalogManufacturerSerializer(serializers.Serializer):
    name = serializers.CharField()
    country = serializers.CharField(allow_null=True)


class CatalogWarrantySerializer(serializers.Serializer):
    months = serializers.IntegerField(min_value=1)
    terms = serializers.CharField(allow_blank=True)


class CatalogItemDocumentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind_name = serializers.CharField()
    title = serializers.CharField()
    number = serializers.CharField(allow_blank=True)
    issued_by = serializers.CharField(allow_blank=True)
    issued_at = serializers.DateField(allow_null=True)
    valid_until = serializers.DateField(allow_null=True)


class CatalogItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=["goods", "service"])
    name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    unit = serializers.CharField()
    category = serializers.CharField(allow_null=True, allow_blank=True)
    category_id = serializers.IntegerField(allow_null=True, required=False)
    price = MoneySerializer(allow_null=True)
    availability = serializers.ChoiceField(choices=["in_stock", "on_order", "expected"])
    lead_time_days = serializers.IntegerField(allow_null=True)
    images = serializers.ListField(child=serializers.CharField(), default=list)
    item = ItemRefSerializer(
        allow_null=True, required=False, help_text="Позиция для строки списка (ЕД-4): миниатюра и артикул"
    )
    attributes = AttributeItemSerializer(many=True, default=list)
    manufacturer = CatalogManufacturerSerializer(allow_null=True, required=False)
    manufacturer_part_number = serializers.CharField(allow_null=True, required=False)
    country_of_origin = serializers.CharField(allow_null=True, required=False)
    warranty = CatalogWarrantySerializer(allow_null=True, required=False)
    # Только в детальной карточке: в списке ключа нет (проекция не кладёт его без `with_documents`).
    documents = CatalogItemDocumentSerializer(many=True, required=False)


class CatalogPageSerializer(serializers.Serializer):
    items = CatalogItemSerializer(many=True)
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    total = serializers.IntegerField()


class PortalUploadResponseSerializer(serializers.Serializer):
    upload_id = serializers.CharField()
    name = serializers.CharField()
    mime_type = serializers.CharField(required=False)
    size_bytes = serializers.IntegerField(required=False)


# ── Чат кабинета (CHAT-1, ADR-0023) ─────────────────────────────────────────────────────────────────────────────────


class _MessageContextRefSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["deal", "quote", "invoice", "act"])
    id = serializers.IntegerField(min_value=1)


class PortalMessageCreateSerializer(serializers.Serializer):
    """`PortalMessageCreate`: текст, ключ повтора Cabinet и необязательная метка документа (вид и id)."""

    text = serializers.CharField(max_length=4000, allow_blank=True, trim_whitespace=False)
    client_message_id = serializers.RegexField(r"^[A-Za-z0-9_-]{8,64}$")
    context = _MessageContextRefSerializer(required=False, allow_null=True)


class PortalMessageReadMarkSerializer(serializers.Serializer):
    last_id = serializers.IntegerField(min_value=1)


def deal_stages(messages) -> dict:
    """Стадии сделок меток ленты одним запросом: `{id сделки: request|project}` (задача «Н»: полем, не по префиксу)."""
    from crm.models import Deal

    ids = {m.context_id for m in messages if m.context_kind == "deal" and m.context_id}
    if not ids:
        return {}
    return {
        pk: ("project" if flag else "request")
        for pk, flag in Deal.objects.filter(pk__in=ids).values_list("pk", "is_project")
    }


def portal_message_data(message, contact_id: int, stages: Optional[dict] = None) -> dict:
    """`PortalMessage` контракта: направление, автор, «моё», текст как есть, метка документа."""
    context = None
    if message.context_kind:
        context = {"kind": message.context_kind, "id": message.context_id, "number": message.context_number}
        if message.context_kind == "deal":
            known = stages if stages is not None else deal_stages([message])
            if message.context_id in known:
                context["stage"] = known[message.context_id]
    return {
        "id": message.pk,
        "direction": message.direction,
        "author_name": None if message.erased else (message.author_name or None),
        "mine": message.author_contact_id is not None and message.author_contact_id == contact_id,
        "text": "" if message.erased else message.text,
        "context": context,
        "created_at": message.created_at,
        "client_message_id": message.client_message_id,
        "erased": message.erased,
    }


_QUOTE_WITHDRAWN = {"CLOSED": "quote_closed", "WITHDRAWN": "quote_withdrawn"}  # коды причин: текст переводит Cabinet


class DocumentVerificationSerializer(serializers.ModelSerializer):
    """`DocumentVerification` контракта (ADR-0024 §6, SIGN-VERIFY-1).

    Для коммерческого предложения (IQ-1) считает живое состояние на момент запроса: действует / срок истёк / заменено
    новой версией / клиент отклонил / отозвано (только если предложение закрыто нами вместе с заявкой). Отдаёт только
    то, что видит клиент: получатель, итог, срок. Себестоимость, маржа и партнёр сюда не попадают. Остальные виды — `validity = null`.
    """

    validity = serializers.SerializerMethodField()
    valid_until = serializers.SerializerMethodField()
    superseded_at = serializers.SerializerMethodField()
    superseded_by_version = serializers.SerializerMethodField()
    version = serializers.SerializerMethodField()
    recipient = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    currency = serializers.SerializerMethodField()

    def _quote(self, obj):
        if obj.kind != "quote":
            return None
        cache = self.__dict__.setdefault("_quote_cache", {})
        if obj.pk not in cache:
            from django.db.models import Q
            from sales.models import Quote

            query = Q(verification_code=obj.code)
            if obj.object_id:
                query |= Q(pk=obj.object_id)
            cache[obj.pk] = (
                Quote.objects.filter(query)
                .select_related("status", "deal__company", "deal__contact", "quote_currency")
                .order_by("-version")
                .first()
            )
        return cache[obj.pk]

    @extend_schema_field(
        serializers.ChoiceField(choices=["valid", "expired", "superseded", "declined", "withdrawn"], allow_null=True)
    )
    def get_validity(self, obj):
        quote = self._quote(obj)
        if quote is None:
            return None
        # Приоритет по фактам: вышла новая версия (даже если эту отклонил клиент) -> клиент отказал ->
        # закрыто нами -> срок истёк. Версии одной сделки — строки `Quote` с `version` +1 (связи-родителя нет).
        if self._newer_sent(obj) is not None:
            return "superseded"
        code = quote.status.code if quote.status is not None else None
        if code == "REJECTED":
            return "declined"
        if code in _QUOTE_WITHDRAWN:
            return "withdrawn"
        if quote.valid_until is not None and quote.valid_until < timezone.localdate():
            return "expired"
        return "valid"

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_valid_until(self, obj):
        quote = self._quote(obj)
        return quote.valid_until if quote else None

    def _newer_sent(self, obj):
        """Ближайшая выпущенная (замороженная) версия после этой; None, если не заменено."""
        quote = self._quote(obj)
        if quote is None:
            return None
        from portal.services.quote_versions import newer_issued_quote

        return newer_issued_quote(quote)

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_superseded_at(self, obj):
        """День, когда клиент получил новую версию (заморозка ближайшей выпущенной); None, если не заменено."""
        newer = self._newer_sent(obj)
        return timezone.localtime(newer.frozen_at).date() if newer else None

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_superseded_by_version(self, obj):
        """Номер версии, которая заменила эту; None, если не заменено."""
        newer = self._newer_sent(obj)
        return newer.version if newer else None

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_version(self, obj):
        quote = self._quote(obj)
        return quote.version if quote else None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_recipient(self, obj):
        quote = self._quote(obj)
        if quote is None:
            return None
        deal = quote.deal
        if deal.company_id:
            return deal.company.name
        return getattr(deal.contact, "name", None) or None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_total(self, obj):
        quote = self._quote(obj)
        return f"{quote.total_incl_vat:.2f}" if quote else None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_currency(self, obj):
        quote = self._quote(obj)
        if quote is None:
            return None
        return quote.quote_currency.code if quote.quote_currency_id else "UZS"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data["validity"] == "withdrawn":
            quote = self._quote(instance)
            data["status"] = "revoked"
            data["revoked_at"] = serializers.DateTimeField().to_representation(quote.updated_at)
            data["revocation_reason"] = _QUOTE_WITHDRAWN[quote.status.code]
        return data

    class Meta:
        from portal.models import PortalDocumentVerification

        model = PortalDocumentVerification
        fields = [
            "code",
            "kind",
            "number",
            "date",
            "company_name",
            "signatory_name",
            "signatory_position",
            "signatory_basis",
            "status",
            "sha256_hash",
            "signed_at",
            "revoked_at",
            "revocation_reason",
            "validity",
            "valid_until",
            "superseded_at",
            "superseded_by_version",
            "version",
            "recipient",
            "total",
            "currency",
        ]


class PartnerPackageDocumentSerializer(serializers.Serializer):
    """ОСН-1: документ пакета, который видит кандидат; открывается по `id` (`contract-pdf?doc=`)."""

    id = serializers.IntegerField()
    base_role = serializers.ChoiceField(choices=BaseRole.choices)
    title = serializers.CharField()
    number = serializers.CharField(allow_blank=True)
    file_kind = serializers.ChoiceField(choices=["pdf", "docx"])
    remark = serializers.CharField(allow_blank=True, help_text="Что кандидат вернул по этому документу.")


class PartnerApplicationSerializer(serializers.ModelSerializer):
    """`PartnerApplication` контракта (ADR-0022, DECISIONS 2026-11-05, PART-ONBOARD)."""

    inn = serializers.CharField(allow_null=True, required=False)
    phone = serializers.CharField(allow_null=True, required=False)
    contract_number = serializers.CharField(allow_null=True, required=False)
    contract_date = serializers.DateField(allow_null=True, required=False)
    contract_draft_sent_at = serializers.DateTimeField(allow_null=True, required=False)
    candidate_agreed_at = serializers.DateTimeField(allow_null=True, required=False)
    candidate_notes = serializers.CharField(allow_null=True, required=False)
    has_contract_pdf = serializers.SerializerMethodField()
    contract_file_kind = serializers.SerializerMethodField()
    has_signed_scan = serializers.SerializerMethodField()
    rejected_reason = serializers.CharField(allow_null=True, required=False)
    documents = serializers.SerializerMethodField()

    class Meta:
        from parties.models import PartnerApplication

        model = PartnerApplication
        fields = [
            "id",
            "status",
            "kind",
            "categories_description",
            "company_name",
            "country",
            "inn",
            "registration_number",
            "contact_name",
            "email",
            "phone",
            "contract_number",
            "contract_date",
            "contract_draft_sent_at",
            "candidate_agreed_at",
            "candidate_notes",
            "has_contract_pdf",
            "contract_file_kind",
            "documents",
            "candidate_returned_at",
            "has_signed_scan",
            "signed_scan_at",
            "rejected_reason",
            "created_at",
            "updated_at",
        ]

    def get_has_contract_pdf(self, obj) -> bool:
        # Договор виден кандидату только после отправки: подготовленный файл для него ещё не существует
        from parties.models import PartnerApplicationStatus

        sent = obj.status in (
            PartnerApplicationStatus.CONTRACT_SENT,
            PartnerApplicationStatus.CANDIDATE_AGREED,
            PartnerApplicationStatus.APPROVED,
        )
        return bool(sent and (getattr(obj, "contract_file", None) or getattr(obj, "contract_pdf", None)))

    def get_has_signed_scan(self, obj) -> bool:
        return bool(getattr(obj, "signed_scan", None))

    @extend_schema_field(PartnerPackageDocumentSerializer(many=True))
    def get_documents(self, obj) -> list:
        """Пакет базовых документов (ОСН-1): виден после отправки, как и сам договор; прежняя заявка — пустой список."""
        import os

        from parties.models import PartnerApplicationStatus

        if obj.from_archive or obj.status not in (
            PartnerApplicationStatus.CONTRACT_SENT,
            PartnerApplicationStatus.CANDIDATE_AGREED,
            PartnerApplicationStatus.APPROVED,
        ):
            return []  # из архива: в Кабинет ничего не уходило
        return [
            {
                "id": row.id,
                "base_role": row.base_role,
                "title": row.title,
                "number": row.number,
                "file_kind": "docx" if os.path.splitext(row.file.name)[1].lower() == ".docx" else "pdf",
                "remark": row.candidate_remark,
            }
            for row in obj.package_documents.all()
        ]

    def get_contract_file_kind(self, obj) -> str | None:
        """`pdf` или `docx` — по чему кандидат читает договор (расширение файла)."""
        import os

        field = getattr(obj, "contract_file", None) or getattr(obj, "contract_pdf", None)
        if not field:
            return None
        return "docx" if os.path.splitext(field.name)[1].lower() == ".docx" else "pdf"

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        # Пустые строки в nullable-полях приводим к None по OpenAPI 3.1 схеме
        for field in ("inn", "registration_number", "phone", "contract_number", "candidate_notes", "rejected_reason"):
            if not ret.get(field):
                ret[field] = None
        ret["country"] = instance.country.code if instance.country else None
        return ret


class PartnerApplicationPublicCreateSerializer(serializers.Serializer):
    company_name = serializers.CharField(max_length=255, min_length=1)
    country = serializers.CharField(max_length=2, allow_blank=True, allow_null=True, required=False, default="")
    inn = serializers.CharField(max_length=32, allow_blank=True, allow_null=True, required=False, default="")
    registration_number = serializers.CharField(
        max_length=64, allow_blank=True, allow_null=True, required=False, default=""
    )
    kind = serializers.ChoiceField(choices=["manufacturer", "supplier", "principal", "other"], default="supplier")
    categories_description = serializers.CharField(max_length=2000, min_length=5)
    contact_name = serializers.CharField(max_length=255, min_length=1)
    email = serializers.EmailField(max_length=254)
    phone = serializers.CharField(max_length=32, allow_blank=True, allow_null=True, required=False, default="")
    language = serializers.ChoiceField(choices=["ru", "uz", "en"], default="ru")
    consent = serializers.BooleanField(required=True)
    website = serializers.CharField(allow_blank=True, allow_null=True, required=False, default="")

    def validate(self, attrs):
        """ИНН длиннее поля компании — 422 сразу (FX-1); у нерезидента без рег. номера он станет рег. номером."""
        inn = (attrs.get("inn") or "").strip()
        # `inn` is the number of an Uzbek company: sent alone, it names the country (COUNTRY-LIST-1)
        if not attrs["country"] and inn and not (attrs.get("registration_number") or "").strip():
            attrs["country"] = "UZ"
        foreign_number = attrs.get("country") != "UZ" and not (attrs.get("registration_number") or "").strip()
        if len(inn) > COMPANY_INN_MAX_LENGTH and not foreign_number:
            raise serializers.ValidationError({"inn": "INN_TOO_LONG"})
        return attrs

    def validate_country(self, value):
        """No country stays no country (COUNTRY-LIST-1): it is never taken for Uzbekistan. An unknown code is refused."""
        from core.models import Country

        code = (value or "").strip().upper()
        if code and not Country.objects.filter(code=code).exists():
            raise serializers.ValidationError("VALIDATION_ERROR")
        return code

    def validate_consent(self, value):
        if not value:
            raise serializers.ValidationError("CONSENT_REQUIRED")
        return value

    def validate_website(self, value):
        if value:
            raise serializers.ValidationError("HONEYPOT_DETECTED")
        return value


class PartnerApplicationClientCreateSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["manufacturer", "supplier", "principal", "other"], default="supplier")
    categories_description = serializers.CharField(max_length=2000, min_length=5)
