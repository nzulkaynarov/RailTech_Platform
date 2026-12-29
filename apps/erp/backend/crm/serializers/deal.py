"""Deal list/detail serializers + the viewer-side helpers.

Split out of the monolithic ``crm/serializers.py`` (ARCH refactor). The seller of every deal is the
own company (BUSINESS §3.3), so the deal owner (`Deal.assigned_to`) is one per deal and the
viewer's side is «staff of the own company» vs «member of the client company».
"""

from datetime import datetime

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from catalog.item_ref import main_photos
from crm.models import Deal

from .quote import QuoteSerializer
from .quote_client_decision import withdrawals_of
from .request_files import RequestFileSerializer


def _authenticated_user(request):
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return user


def _viewer_is_staff(request) -> bool:
    """Сотрудник компании-владельца (или администратор). Считается один раз на запрос — список
    сделок спрашивает это для каждой строки."""
    user = _authenticated_user(request)
    if user is None:
        return False
    cached = getattr(request, "_viewer_is_staff", None)
    if cached is None:
        from accounts.services import sees_all_deals

        cached = sees_all_deals(user)
        try:
            request._viewer_is_staff = cached
        except AttributeError:
            pass
    return cached


def _assigned_to_display(obj):
    """Owner display name, falling back to email since invited members often have a blank full
    name. None if unclaimed."""
    if not obj.assigned_to_id:
        return None
    assignee = obj.assigned_to
    return assignee.get_full_name() or assignee.email


def _viewer_is_seller(obj, request) -> bool:
    """Смотрит ли зритель на ЭТУ сделку со стороны продавца — то есть он сотрудник своей компании.

    Сторону считает СЕРВЕР, клиент её ЧИТАЕТ (GitHub `viewerCanUpdate`, Salesforce
    `UserRecordAccess`, Odoo Portal сверяет партнёра на сервере).
    """
    return _viewer_is_staff(request)


def _viewer_can_release(obj, context):
    """Может ли зритель вернуть эту сделку в очередь.

    Считает СЕРВЕР тем же предикатом, что и `release_deal`: владелец записи ИЛИ сотрудник с
    правом `deal.assign` по роли (RESP-3: администратора в правиле нет).
    """
    from accounts.services import holds_by_role

    user = _authenticated_user(context.get("request"))
    # Возвращать нечего, пока запись никем не взята.
    if user is None or not obj.assigned_to_id:
        return False
    if obj.assigned_to_id == user.id:
        return True
    cached = context.get("viewer_assigns")  # one answer for every row of the response
    if cached is None:
        cached = context["viewer_assigns"] = holds_by_role(user, "deal.assign")  # RESP-3: по роли, не администратор
    return cached


class DealRowsSerializer(serializers.ListSerializer):
    """The page of the deals list: what every row would otherwise read on its own is read here once (DEALS-LIST-1).
    Quotes, lines, charges, invoices and acts are prefetched by the view."""

    def to_representation(self, data):
        rows = list(data)
        quotes = [quote for quote in (deal.active_quote for deal in rows) if quote is not None]
        products = [item.product_id for quote in quotes for item in quote.items.all()]
        photos = main_photos(products)
        self.context["item_photos"] = {quote.pk: photos for quote in quotes}
        self.context["withdrawals"] = withdrawals_of(quotes)
        return super().to_representation(rows)


class DealListSerializer(serializers.ModelSerializer):
    """MED-3: Optimized list serializer with human-readable names."""

    stage_name = serializers.CharField(source="stage.name", read_only=True)
    stage_code = serializers.CharField(source="stage.code", read_only=True)
    company_name = serializers.CharField(source="company.name", read_only=True, allow_null=True)
    # Offline client (Deal.contact) — so the send composer can name the recipient the backend
    # will actually resolve (resolve_quote_recipient falls back to the contact's email).
    contact_name = serializers.CharField(source="contact.name", read_only=True, allow_null=True)
    active_quote = QuoteSerializer(read_only=True, allow_null=True)
    execution_complete = serializers.SerializerMethodField()
    # Deal owner in the back office (ADR-0006 Move 2): one per deal — the seller is the own company.
    assigned_to = serializers.SerializerMethodField()
    assigned_to_name = serializers.SerializerMethodField()
    assigned_at = serializers.SerializerMethodField()
    viewer_can_release = serializers.SerializerMethodField()
    # Сторона зрителя относительно ЭТОЙ сделки — считает сервер (см. `_viewer_is_seller`).
    viewer_is_seller = serializers.SerializerMethodField()

    def get_viewer_is_seller(self, obj) -> bool:
        return _viewer_is_seller(obj, self.context.get("request"))

    def get_assigned_to(self, obj) -> int | None:
        return obj.assigned_to_id

    def get_assigned_to_name(self, obj) -> str | None:
        return _assigned_to_display(obj)

    def get_assigned_at(self, obj) -> datetime | None:
        return obj.assigned_at

    def get_viewer_can_release(self, obj) -> bool:
        return _viewer_can_release(obj, self.context)

    def get_execution_complete(self, obj) -> bool:
        """Исполнение закрыто целиком (оплата + поставка + акт) — НЕ то же, что «сделка выиграна».

        O4: `CLOSED_WON` наступает при подписании договора, когда покупателю ещё платить и
        принимать. Слово «Завершено» в интерфейсе опирается на этот флаг, а не на стадию.
        """
        from crm.services.deal_documents import deal_execution_is_complete

        return deal_execution_is_complete(obj)

    class Meta:
        model = Deal
        list_serializer_class = DealRowsSerializer
        fields = [
            "id",
            "number",
            "process",
            "urgency",
            "title",
            "company",
            "company_name",
            "contact_name",
            "stage",
            "stage_code",
            "stage_name",
            "total_value",
            "manager",
            "assigned_to",
            "assigned_to_name",
            "assigned_at",
            "viewer_can_release",
            "viewer_is_seller",
            "active_quote",
            "execution_complete",
            "created_at",
        ]
        read_only_fields = ["number", "process", "urgency"]


class DealDetailSerializer(serializers.ModelSerializer):
    """MED-3: Full detail serializer with quotes."""

    quotes = QuoteSerializer(many=True, read_only=True)
    active_quote = QuoteSerializer(read_only=True, allow_null=True)
    stage_name = serializers.CharField(source="stage.name", read_only=True)
    stage_code = serializers.CharField(source="stage.code", read_only=True)
    company_name = serializers.CharField(source="company.name", read_only=True, allow_null=True)
    # Offline client (Deal.contact) — so the send composer can name the recipient the backend
    # will actually resolve (resolve_quote_recipient falls back to the contact's email).
    contact_name = serializers.CharField(source="contact.name", read_only=True, allow_null=True)
    client_name = serializers.CharField(source="client.get_full_name", read_only=True)
    manager_name = serializers.CharField(source="manager.get_full_name", read_only=True)
    # Deal owner in the back office (ADR-0006 Move 2): one per deal — the seller is the own company.
    assigned_to = serializers.SerializerMethodField()
    assigned_to_name = serializers.SerializerMethodField()
    assigned_at = serializers.SerializerMethodField()
    viewer_can_release = serializers.SerializerMethodField()
    # Сторона зрителя относительно ЭТОЙ сделки — считает сервер (см. `_viewer_is_seller`).
    viewer_is_seller = serializers.SerializerMethodField()
    execution_complete = serializers.SerializerMethodField()
    # FIX-67: сколько строк в заявке клиента и её текст — от них зависят кнопки карточки заявки.
    request_lines_count = serializers.SerializerMethodField()
    request_text = serializers.SerializerMethodField()
    request_files = serializers.SerializerMethodField()
    request_number = serializers.SerializerMethodField()

    def get_viewer_is_seller(self, obj) -> bool:
        return _viewer_is_seller(obj, self.context.get("request"))

    def get_assigned_to(self, obj) -> int | None:
        return obj.assigned_to_id

    def get_assigned_to_name(self, obj) -> str | None:
        return _assigned_to_display(obj)

    def get_assigned_at(self, obj) -> datetime | None:
        return obj.assigned_at

    def get_viewer_can_release(self, obj) -> bool:
        return _viewer_can_release(obj, self.context)

    def get_request_lines_count(self, obj) -> int:
        """Строки заявки клиента (портал / передача CRM / прежнее «КП заявки») — не позиции КП продавца."""
        from crm.services.draft_quote import deal_request_lines_count

        return deal_request_lines_count(obj)

    def get_request_text(self, obj) -> str:
        """Заявка словами: полный текст клиента, иначе комментарий сделки."""
        from crm.services.draft_quote import deal_request_text

        return deal_request_text(obj)

    def get_request_number(self, obj) -> str:
        """Номер заявки: остаётся у проекта после принятия КП, когда `number` уже номер проекта."""
        from sales.services.deal_numbers import request_number_of

        return request_number_of(obj)

    @extend_schema_field(RequestFileSerializer(many=True))
    def get_request_files(self, obj) -> list:
        """Файлы заявки клиента (СЦ-10): исходники заявки на сделке — имя и дата, скачивание отдельным адресом."""
        from crm.services.draft_quote import deal_request_files

        return RequestFileSerializer(deal_request_files(obj), many=True).data

    def get_execution_complete(self, obj) -> bool:
        """Исполнение закрыто целиком (оплата + поставка + акт) — НЕ то же, что «сделка выиграна».

        O4: `CLOSED_WON` наступает при подписании договора, когда покупателю ещё платить и
        принимать. Слово «Завершено» в интерфейсе опирается на этот флаг, а не на стадию.
        """
        from crm.services.deal_documents import deal_execution_is_complete

        return deal_execution_is_complete(obj)

    class Meta:
        model = Deal
        fields = [
            "id",
            "number",
            "process",
            "urgency",
            "company",
            "company_name",
            "contact_name",
            "client",
            "client_name",
            "manager",
            "manager_name",
            "assigned_to",
            "assigned_to_name",
            "assigned_at",
            "viewer_can_release",
            "viewer_is_seller",
            "stage",
            "stage_code",
            "stage_name",
            "title",
            "notes",
            "active_quote",
            "quotes",
            "execution_complete",
            "request_lines_count",
            "request_text",
            "request_files",
            "request_number",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["number", "process", "urgency"]
        extra_kwargs = {
            "company": {"required": False},
            "client": {"required": False},
        }
