"""КП document serializers: the approval-chain step and the full `Quote`.

Split out of the monolithic ``crm/serializers.py`` (ARCH refactor) — behaviour
unchanged. ``QuoteSerializer`` nests the item / charge serializers and applies the
seller-only redaction of the КП-level cost breakdown (charges, margin, FX).
"""

from decimal import Decimal

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from crm.models import Quote, QuoteApprovalStep
from master_data.models import Currency
from master_data.serializers import DeliveryBasisSerializer

from .charge import QuoteChargeSerializer
from .item import QuoteItemSerializer
from .projects import RefusalPersonSerializer
from .quote_client_decision import (
    QuoteClientDecisionMetaSerializer,
    QuoteWithdrawalSerializer,
    client_decision_of,
    withdrawal_of,
)
from .viewer import sees_costs


class QuoteClientLinkSerializer(serializers.Serializer):
    """Ссылка клиента на КП в Кабинете (ДК-1): что отправитель видит на документе и что может отозвать."""

    state = serializers.ChoiceField(choices=["none", "active", "revoked", "expired", "superseded"])
    recipient_hint = serializers.CharField(allow_null=True, help_text="Адрес получателя, замаскированный")
    expires_at = serializers.DateTimeField(allow_null=True, help_text="Когда гаснет самая поздняя живая ссылка")
    first_opened_at = serializers.DateTimeField(allow_null=True)
    last_opened_at = serializers.DateTimeField(allow_null=True)


class QuoteEconomicsSerializer(serializers.Serializer):
    """Documentation-only shape of ``compute_quote_economics()`` as it lands in the API.

    NOT used for (de)serialization — ``QuoteSerializer.get_economics`` builds the dict by hand
    and stringifies every ``Decimal``. This class exists so drf-spectacular emits a real object
    schema (and therefore a real TypeScript type) instead of an opaque ``{[key]: unknown}``,
    which let the backend and the SPA drift silently — the below-floor gate reads
    ``below_floor`` / ``below_cost`` / ``min_margin_percent`` off a hand-written local type.

    The service has exactly ONE unconditional ``return`` with these 13 keys, so every field is
    always present — none is ``required=False``. The OBJECT itself is nullable: the serializer
    returns ``None`` when the view did not ask for economics (``include_economics``) or when the
    viewer lacks ``quote.view_cost_margin`` (``_can_see_costs``). Keep this in sync with
    ``crm/services/quotes/pricing.py::compute_quote_economics`` —
    ``crm/tests/test_quote_economics_schema.py`` fails if they diverge.
    """

    # Decimals are stringified by get_economics() → strings on the wire, not numbers.
    total_landed_cost = serializers.CharField(help_text="Себестоимость (landed cost × qty) по billable-строкам.")
    gross_profit = serializers.CharField(help_text="Валовая прибыль = subtotal − total_landed_cost.")
    gross_margin_percent = serializers.CharField(help_text="Валовая маржа НА ЦЕНЕ (прибыль/цена), 1 знак.")
    deal_margin_percent = serializers.CharField(
        help_text="Маржа сделки после всех расходов, % (операционная прибыль / выручка без НДС), вниз до 0,1: "
        "по ней проверяется порог."
    )
    markup_percent = serializers.CharField(help_text="Наценка на себестоимость (справочно), 1 знак.")
    charge_cost_total = serializers.CharField(help_text="Реальная себестоимость статей затрат для продавца.")
    in_price_selling_cost = serializers.CharField(help_text="Расходы реализации «в цене» (РАСЧ-3 (2)), всего по КП.")
    selling_expenses = serializers.CharField(
        help_text="Расходы реализации: реальная себестоимость статей-строк + расходы реализации «в цене»."
    )
    operating_profit = serializers.CharField(
        help_text="tax_exclusive − total_landed_cost − selling_expenses (реальный операционный результат)."
    )
    below_cost = serializers.BooleanField(help_text="Жёсткий стоп: цена не покрывает себестоимость + статьи.")
    below_floor = serializers.BooleanField(
        help_text="Маржа сделки ниже порога компании → путь предупреждение+согласование."
    )
    min_margin_percent = serializers.CharField(help_text="Порог маржи компании (CompanySettings), %.")
    target_margin_percent = serializers.CharField(help_text="Целевая маржа компании (CompanySettings), %.")
    fx_missing = serializers.ListField(
        child=serializers.CharField(),
        help_text="Коды валют без разрешимого курса — блокируют submit/send (KP-01).",
    )


class QuoteChannelStateSerializer(serializers.Serializer):
    """Канал отправки КП клиенту и его доступность по контактам клиента (D17G-2, `quote_auto_send._CHECKS`)."""

    channel = serializers.ChoiceField(choices=["telegram", "cabinet", "email"])
    available = serializers.BooleanField()
    reason = serializers.CharField(
        allow_null=True,
        help_text=(
            "Почему канал недоступен: CONTACT_TELEGRAM_REQUIRED, CLIENT_NOT_IN_CRM, CABINET_NOT_INVITED, "
            "CONTACT_EMAIL_REQUIRED; null — доступен"
        ),
    )


class QuoteChannelAvailabilitySerializer(serializers.Serializer):
    """Доступность каналов отправки КП по фактическим контактам клиента (D17G-2)."""

    contact_name = serializers.CharField(allow_null=True, help_text="Кому уйдёт КП: контакт сделки или клиента")
    company_id = serializers.IntegerField(
        allow_null=True, help_text="Компания клиента: куда вести «добавьте e-mail» (КОНТ-1)"
    )
    contact_id = serializers.IntegerField(
        allow_null=True, help_text="Контакт, которому уйдёт КП, если он есть (КОНТ-1)"
    )
    contact_archived = serializers.BooleanField(
        default=False, help_text="Контакт заявки удалён (в архиве): получателя нет, главный его не заменяет"
    )
    from_name = serializers.CharField(
        allow_blank=True, help_text="Исполнитель заявки — от чьего имени уходит КП; пусто — подпишет компания (OUTBOX)"
    )
    signature_executor_id = serializers.IntegerField(
        allow_null=True, help_text="CRM id того, кто подпишет письмо КП; null — подпишет компания (SIG-3)"
    )
    language = serializers.CharField(help_text="Язык письма получателю: ru, uz, en (OUTBOX)")
    contact_email = serializers.CharField(
        allow_blank=True,
        help_text="Адрес получателя письма — строка «Кому» окна «Отправка», как у счёта и договора (OUTBOX)",
    )
    reply_to = serializers.ListField(
        child=serializers.CharField(), help_text="Адрес для ответа: почта исполнителя заявки (OUTBOX, DOC-REPLY-TO)"
    )
    reply_to_company_mailbox = serializers.BooleanField(
        help_text="Входящий ящик компании добавляется к адресу для ответа почтовым сервисом CRM"
    )
    channels = QuoteChannelStateSerializer(many=True)


class QuoteMailDocumentSerializer(serializers.Serializer):
    """Документ товара, который можно приложить к письму КП (QUOTE-ITEM-DOCS): видимый клиенту, без файла и имени загрузки."""

    id = serializers.IntegerField()
    title = serializers.CharField()
    kind_name = serializers.CharField()
    number = serializers.CharField(allow_blank=True)
    file_name = serializers.CharField(help_text="Имя вложения в письме: название документа и расширение файла")
    size_bytes = serializers.IntegerField()


class QuoteFxOverrideInfoSerializer(serializers.Serializer):
    """Договорной курс финансиста (M1-ERP-08): курс, причина, кто и когда задал."""

    rate = serializers.CharField(help_text="UZS за 1 единицу валюты.")
    reason = serializers.CharField(help_text="Причина ручного курса (обязательна).")
    set_by_name = serializers.CharField(help_text="Кто задал курс.")
    set_at = serializers.CharField(allow_null=True, help_text="Когда задан (ISO-8601, Ташкент).")


class QuoteFxRateSerializer(serializers.Serializer):
    """Курс КП по одной валюте (M1-ERP-08) — «Курс на <дата>: 1 USD = … UZS (источник)».

    Только для документации схемы (тип фронтенда): строки собирает
    `sales.services.quote_fx.quote_fx_rates`. Видно только с `quote.view_cost_margin`.
    """

    currency = serializers.CharField(help_text="Код валюты ISO-4217.")
    rate = serializers.CharField(
        allow_null=True, help_text="Действующий курс КП (договорной или снимок); null — курса нет."
    )
    rate_date = serializers.CharField(allow_null=True, help_text="Дата действующего курса (YYYY-MM-DD).")
    source = serializers.CharField(
        allow_null=True, help_text="CBU / MANUAL (справочник) / OVERRIDE (договорной курс КП)."
    )
    snapshot_rate = serializers.CharField(allow_null=True, help_text="Курс справочника в снимке КП.")
    snapshot_rate_date = serializers.CharField(allow_null=True, help_text="Дата курса снимка.")
    snapshot_source = serializers.CharField(allow_null=True, help_text="Источник курса снимка.")
    override = QuoteFxOverrideInfoSerializer(allow_null=True, help_text="Договорной курс, если задан.")
    missing = serializers.BooleanField(help_text="Курса нет — блокирует согласование, PDF и отправку.")


class QuoteApprovalStepSerializer(serializers.ModelSerializer):
    """One node of the КП approval chain — assigned vs actual approver, status, and whether
    the requesting user may act on it right now (current stage + has the permission)."""

    approver_name = serializers.SerializerMethodField()
    acted_by_name = serializers.SerializerMethodField()
    can_act = serializers.SerializerMethodField()

    class Meta:
        model = QuoteApprovalStep
        fields = [
            "id",
            "order",
            "participation",
            "status",
            "approver",
            "approver_name",
            "approver_role",
            "acted_by",
            "acted_by_name",
            "is_mandatory",
            "is_auto",
            "trigger_reason",
            "comment",
            "decided_at",
            "created_at",
            "can_act",
        ]

    @staticmethod
    def _member_name(member):
        user = getattr(member, "user", None)
        if not user:
            return ""
        return f"{user.first_name} {user.last_name}".strip() or user.email

    def get_approver_name(self, obj) -> str:
        return self._member_name(obj.approver)

    def get_acted_by_name(self, obj) -> str:
        user = obj.acted_by
        return (f"{user.first_name} {user.last_name}".strip() or user.email) if user else ""

    def get_can_act(self, obj) -> bool:
        from crm.services.approvals import _active_order, may_act_on_step
        from crm.services.quotes import _quote_owner_company_id

        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        if obj.status != "PENDING" or obj.participation == "INFORMED":
            return False
        quote = obj.quote
        if not getattr(quote, "status", None) or quote.status.code != "PENDING_APPROVAL":
            return False
        if obj.order != _active_order(quote):
            return False
        company_id = _quote_owner_company_id(quote)
        return bool(company_id) and may_act_on_step(obj, user, company_id)


class QuoteClientCommentSerializer(serializers.Serializer):
    """Комментарий к КП: автор `client` (контакт из кабинета) или `manager` (сотрудник), имя, текст, время."""

    id = serializers.IntegerField(read_only=True)
    author = serializers.SerializerMethodField()
    author_name = serializers.SerializerMethodField()
    text = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)

    def get_author(self, comment) -> str:
        return "manager" if comment.author_user_id else "client"

    def get_author_name(self, comment) -> str:
        if comment.author_user_id:
            return comment.author_user.get_full_name() or comment.author_user.email
        return comment.author_contact.name if comment.author_contact_id else ""


class QuoteSerializer(serializers.ModelSerializer):
    items = QuoteItemSerializer(many=True, read_only=True)
    status_name = serializers.CharField(source="status.name", read_only=True)
    status_code = serializers.CharField(source="status.code", read_only=True)
    # Presentation currency as code ("UZS") in both directions, like frozen_currency on items.
    quote_currency = serializers.SlugRelatedField(
        slug_field="code",
        queryset=Currency.objects.all(),
        required=False,
        allow_null=True,
    )
    # Default COST currency new lines inherit (UI convenience) — code in both directions.
    cost_currency_default = serializers.SlugRelatedField(
        slug_field="code",
        queryset=Currency.objects.all(),
        required=False,
        allow_null=True,
    )
    # Incoterm responsibility flags drive cost-row visibility in the КП builder.
    delivery_basis_data = DeliveryBasisSerializer(source="delivery_basis", read_only=True)
    # Internal cost breakdown — gated to seller/admin in to_representation().
    charges = QuoteChargeSerializer(many=True, read_only=True)
    # Effective КП delivery term = override (delivery_lead_time_days) or max(line lead times).
    effective_delivery_lead_time_days = serializers.SerializerMethodField()
    # Seller unit economics (landed cost / gross profit / margin / operating profit / loss flags).
    # Cost-gated AND only computed when the view asks (include_economics) — keeps it off list
    # endpoints (no N+1) and hidden from a viewer without quote.view_cost_margin.
    economics = serializers.SerializerMethodField()
    # Internal approval chain (only on the single-quote/deal detail, same gate as economics).
    approval_steps = serializers.SerializerMethodField()
    # Комментарии клиента из кабинета (B-CABFIX-1): Платформа показывает их в карточке КП.
    client_comments = serializers.SerializerMethodField()
    # Current market FX rates ({code: "rate"}) for the frontend pricing mirror — a preview of the
    # rate a line's cost currency WOULD get before it is frozen into fx_snapshot / fx_manual.
    fx_market = serializers.SerializerMethodField()
    # M1-ERP-08 «курс на дату КП»: курсы с датой и источником, режим (живой черновик / зафиксировано).
    fx_rates = serializers.SerializerMethodField()
    fx_mode = serializers.SerializerMethodField()
    # Решение директора в EDS (C1-G-5): пустая строка — решения по текущей редакции ещё нет.
    director_decision = serializers.CharField(
        read_only=True,
        help_text="Последнее решение директора в EDS по текущей редакции: approve, return (на доработку), reject; пусто — нет",
    )
    send_channels = serializers.ListField(
        child=serializers.CharField(),
        read_only=True,
        help_text="Каналы отправки клиенту, выбранные директором при одобрении (telegram, cabinet, email)",
    )
    send_report = serializers.JSONField(
        read_only=True,
        help_text=(
            "Итог автоотправки после одобрения директором (ERP-11): requested, sent_via, skipped [{channel, reason}], "
            "error; пусто — автоотправки не было"
        ),
    )

    # D17G-2: доступность каналов отправки по контактам клиента и право текущего сотрудника отправить КП — только в
    # карточке одного КП (как экономика: в списках — null, без запросов на строку) и только сотрудникам продавца.
    channel_availability = serializers.SerializerMethodField()
    mail_documents = serializers.SerializerMethodField()
    can_send = serializers.SerializerMethodField()
    send_who_can = serializers.SerializerMethodField(
        help_text="WAY-TAILS-1: в карточке КП, когда этот сотрудник отправить не может, — кто может (только своим)"
    )
    partner_price_until = serializers.SerializerMethodField()
    # A1 волны 18a: решение клиента, записанное сотрудником по подтверждению клиента, и право его записать.
    client_decision = serializers.SerializerMethodField()
    can_record_client_decision = serializers.SerializerMethodField()
    # QUOTE-WITHDRAW-REVISE: «Отозвать и исправить» доступно; кто, когда и почему отозвал (статус «Отозвано нами»).
    can_withdraw = serializers.SerializerMethodField()
    can_revise_before_send = serializers.SerializerMethodField()
    superseded_by_version = serializers.SerializerMethodField()
    withdrawn = serializers.SerializerMethodField()

    @extend_schema_field(serializers.BooleanField(allow_null=True))
    def get_can_withdraw(self, obj) -> bool | None:
        """Отправленное КП, ждущее решения клиента, можно отозвать и исправить (`quote.build`); только в карточке КП."""
        if not self.context.get("include_economics"):
            return None
        from crm.services.calculation import can_withdraw

        user = getattr(self.context.get("request"), "user", None)
        return bool(user and getattr(user, "is_authenticated", False) and can_withdraw(obj.deal, obj, user))

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_superseded_by_version(self, obj) -> int | None:
        """Версия, заменившая эту до отправки («Исправить»): статус «Закрыто» остаётся, слово даёт более поздняя версия
        заявки — «Заменена версией N». Закрытое вместе с заявкой (позднее версии нет) — `None`; только в карточке КП."""
        if not self.context.get("include_economics"):
            return None
        if not obj.status_id or obj.status.code != "CLOSED":
            return None
        from django.db.models import Min

        return Quote.objects.filter(deal_id=obj.deal_id, version__gt=obj.version).aggregate(v=Min("version"))["v"]

    @extend_schema_field(serializers.BooleanField(allow_null=True))
    def get_can_revise_before_send(self, obj) -> bool | None:
        """Одобренное, но не отправленное КП можно исправить (`quote.build`); только в карточке КП."""
        if not self.context.get("include_economics"):
            return None
        from crm.services.calculation import can_revise_before_send

        user = getattr(self.context.get("request"), "user", None)
        return bool(user and getattr(user, "is_authenticated", False) and can_revise_before_send(obj.deal, obj, user))

    @extend_schema_field(QuoteWithdrawalSerializer(allow_null=True))
    def get_withdrawn(self, obj) -> dict | None:
        loaded = self.context.get("withdrawals")  # the list reads them for all rows at once
        return loaded[obj.pk] if loaded is not None and obj.pk in loaded else withdrawal_of(obj)

    # ДК-1: ссылка клиента на КП в Кабинете (состояние, кому, открывали ли) — для «Отозвать ссылку» в Платформе.
    client_link = serializers.SerializerMethodField()

    @extend_schema_field(QuoteClientLinkSerializer(allow_null=True))
    def get_client_link(self, obj) -> dict | None:
        """Ссылка получателя КП в Кабинет: только в карточке одного КП и только сотрудникам продавца."""
        if not self.context.get("include_economics"):
            return None
        from portal.services.doc_links import client_link_summary

        return client_link_summary(obj)

    @extend_schema_field(QuoteClientDecisionMetaSerializer(allow_null=True))
    def get_client_decision(self, obj) -> dict | None:
        return client_decision_of(obj)

    @extend_schema_field(serializers.BooleanField(allow_null=True))
    def get_can_record_client_decision(self, obj) -> bool | None:
        """«Клиент принял / отклонил» доступно: КП отправлено и у сотрудника `deal.manage` (только в карточке КП)."""
        if not self.context.get("include_economics"):
            return None
        from crm.services.quotes.client_decision import can_record

        return can_record(getattr(self.context.get("request"), "user", None), obj)

    @extend_schema_field(QuoteChannelAvailabilitySerializer(allow_null=True))
    def get_channel_availability(self, obj) -> dict | None:
        if not self.context.get("include_economics"):
            return None
        from sales.services.quote_auto_send import channel_availability

        return channel_availability(obj)

    @extend_schema_field(QuoteMailDocumentSerializer(many=True, allow_null=True))
    def get_mail_documents(self, obj) -> list | None:
        """Документы позиций КП, видимые клиенту (одно правило с Кабинетом): блок «Документы товаров» окна отправки.
        Только в карточке одного КП; у КП без таких документов — пустой список."""
        if not self.context.get("include_economics"):
            return None
        from crm.services.quotes import mail_documents

        return mail_documents.offered_for_window(obj)

    @extend_schema_field(serializers.BooleanField(allow_null=True))
    def get_can_send(self, obj) -> bool | None:
        """Текущий сотрудник может отправить КП клиенту (`quote.send` и менеджер заявки или `quote.review`)."""
        if not self.context.get("include_economics"):
            return None
        from crm.services.quotes import can_send_quote_to_client

        user = getattr(self.context.get("request"), "user", None)
        return bool(user and can_send_quote_to_client(user, obj))

    @extend_schema_field(RefusalPersonSerializer(many=True, allow_null=True))
    def get_send_who_can(self, obj) -> list | None:
        """WAY-TAILS-1: who may send this quote, in the card only and only when the viewer may not."""
        can_send = self.get_can_send(obj)
        if can_send is None:
            return None
        if can_send:
            return []
        from accounts.services.permissions import is_seller
        from crm.services.quotes.access import quote_senders

        user = getattr(self.context.get("request"), "user", None)
        return quote_senders(obj) if user and is_seller(user) else []

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_partner_price_until(self, obj) -> str | None:
        """До какой даты действуют цены партнёров в КП: самая ранняя дата из предложений, чьи цены стоят в строках расчёта.
        Только в карточке одного КП; цен партнёров нет или срок у них не указан — `null`."""
        if not self.context.get("include_economics"):
            return None
        from django.db.models import Min

        found = obj.items.filter(calc__partner_priced=True, offer__valid_until__isnull=False).aggregate(
            until=Min("offer__valid_until")
        )["until"]
        return found.isoformat() if found else None

    @extend_schema_field(QuoteFxRateSerializer(many=True))
    def get_fx_rates(self, obj) -> list:
        from sales.services.quote_fx import line_currency_codes, quote_fx_rates

        # Валюты строк — только в детальном КП (позиции уже предзагружены вьюхой); в списках —
        # снимок и договорные курсы, без лишних запросов.
        codes = line_currency_codes(obj.items.all()) if self.context.get("include_economics") else None
        return quote_fx_rates(obj, codes)

    @extend_schema_field(serializers.ChoiceField(choices=["live", "fixed"]))
    def get_fx_mode(self, obj) -> str:
        """live — черновик по текущему курсу; fixed — курсы зафиксированы (согласование и дальше)."""
        from sales.services.quote_fx import rates_are_live

        return "live" if rates_are_live(obj) else "fixed"

    def get_fx_market(self, obj) -> dict:
        """Current market rate_to_uzs for every ACTIVE currency, as a {code: "rate"} map (UZS = 1).

        Lets `usePricingMirror` recompute a line whose cost currency is NOT yet in the КП's
        fx_snapshot/fx_manual — instead of showing «пересчёт после сохранения». This is the PUBLIC
        reference rate, NOT the seller's chosen/frozen rate (those stay in fx_snapshot/fx_manual). A
        currency with no known rate is OMITTED so the mirror keeps its honest «no rate» marker.

        Rates come from get_rate_to_uzs, which reads the LOCAL ExchangeRate table only (the CBU
        fetch is a Celery job) — no network call runs in the request path. Currencies are a small
        lookup, so the per-currency read is bounded (Performance Conventions)."""
        # Same include_economics gate as economics/approval_steps: the mirror lives only on the
        # КП builder (detail view). Without this, every deal row in a LIST endpoint would pay
        # ~(1 + N_currencies) ExchangeRate queries — the exact N+1 the gate exists to prevent.
        if not self.context.get("include_economics"):
            return {}
        from finance.services.fx import max_rate_age_days

        from master_data.fx import get_rate_to_uzs

        max_age = max_rate_age_days()  # один раз на ответ, а не на каждую валюту (FIX-54, F-15)
        rates: dict = {}
        for code in Currency.objects.filter(is_active=True).values_list("code", flat=True):
            normalized = (code or "").upper()
            if not normalized:
                continue
            rate = get_rate_to_uzs(normalized, max_age_days=max_age)
            if rate is not None:
                rates[normalized] = str(rate)
        return rates

    def get_effective_delivery_lead_time_days(self, obj) -> int:
        from crm.services import effective_quote_lead_time

        # Lines loaded together with their calc rows are reused; otherwise the service reads them itself.
        items = None
        if "items" in getattr(obj, "_prefetched_objects_cache", {}):
            loaded = obj.items.all()
            if all("calc" in item._state.fields_cache for item in loaded):
                items = loaded
        return effective_quote_lead_time(obj, items)

    @extend_schema_field(QuoteClientCommentSerializer(many=True))
    def get_client_comments(self, obj) -> list:
        """Комментарии к КП из кабинета клиента (B-CABFIX-1, `portal.QuoteComment`); только в карточке одного КП."""
        if not self.context.get("include_economics"):
            return []
        comments = obj.client_comments.select_related("author_contact", "author_user").all()
        return QuoteClientCommentSerializer(comments, many=True).data

    def get_approval_steps(self, obj) -> list:
        if not self.context.get("include_economics"):
            return []
        steps = obj.approval_steps.select_related("approver__user", "approver_role", "acted_by").all()
        return QuoteApprovalStepSerializer(steps, many=True, context=self.context).data

    @extend_schema_field(QuoteEconomicsSerializer(allow_null=True))
    def get_economics(self, obj) -> dict | None:
        if not self.context.get("include_economics"):
            return None
        if not self._can_see_costs(obj):
            return None
        from crm.services.quotes import compute_quote_economics

        return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in compute_quote_economics(obj).items()}

    class Meta:
        model = Quote
        fields = [
            "id",
            "deal",
            "version",
            "number",
            "status",
            "status_code",
            "status_name",
            "prepared_by",
            "delivery_basis",
            "delivery_basis_data",
            "quote_currency",
            "cost_currency_default",
            "fx_snapshot",
            "fx_manual",
            "fx_market",
            "fx_rates",
            "fx_mode",
            "fx_fixed_at",
            "tax_country",
            "vat_rate",
            "margin_percent",
            "subtotal_excl_vat",
            "charges_total",
            "vat_amount",
            "total_incl_vat",
            "delivery_lead_time_days",
            "effective_delivery_lead_time_days",
            "delivery_note",
            "valid_until",
            "payment_terms",
            "notes",
            "pdf_file",
            "frozen_at",
            # Wave A/B post-send tracking: when the client first opened the public КП page,
            # whether the public link is revoked, and the token itself (seller-only — see
            # _SELLER_ONLY_FIELDS: it grants client-projection access and must not reach the buyer).
            "first_viewed_at",
            "public_token_revoked",
            "public_access_token",
            "approved_by",
            "approved_at",
            # Решение директора в EDS (EDS-03, C1-G-5): ИСХ-номер одобренного КП, решение и комментарий (возврат на
            # доработку — `director_decision = return` у черновика), каналы отправки. Только чтение: пишет обработчик
            # `eds.approval.decided`.
            "outgoing_number",
            "director_decision",
            "director_comment",
            "send_channels",
            "send_report",
            "channel_availability",
            "mail_documents",
            "can_send",
            "send_who_can",
            "partner_price_until",
            "client_decision",
            "can_record_client_decision",
            "can_withdraw",
            "can_revise_before_send",
            "superseded_by_version",
            "withdrawn",
            "client_link",
            "client_reject_reason",
            "items",
            "charges",
            "economics",
            "approval_steps",
            "client_comments",
            "created_at",
            "updated_at",
        ]
        # Версию КП назначает СЕРВЕР (perform_create: max(version)+1). Без явного отключения
        # DRF генерирует UniqueTogetherValidator по unique_together=(deal, version) и проверяет
        # его ДО perform_create с дефолтом version=1 → второй POST на ту же сделку падал 400
        # «должны производить массив с уникальными значениями»: кнопка «Create new version»
        # не работала НИКОГДА (v1 у сделки есть всегда). Найдено прогоном глазами 2026-08-17.
        validators = []
        read_only_fields = [
            "version",
            "number",
            # Статус ведут только сервисы жизненного цикла (согласование, отправка, отзыв): запись через PATCH
            # позволяла продавцу одним запросом перевести КП в READY_TO_SEND мимо цепочки или вернуть в DRAFT
            # и снять блокировку правок (FIX-55, D-04).
            "status",
            "subtotal_excl_vat",
            "charges_total",
            "vat_amount",
            "total_incl_vat",
            # Курсы КП (M1-ERP-08): снимок ведёт движок; договорной курс — только эндпоинт
            # fx-override (право finance.rates, с причиной, в журнал), не PATCH КП.
            "fx_snapshot",
            "fx_manual",
            "fx_fixed_at",
            "effective_delivery_lead_time_days",
            "first_viewed_at",
            "public_token_revoked",
            "public_access_token",
            "approved_by",
            "approved_at",
            "outgoing_number",
            "director_decision",
            "director_comment",
            "send_channels",
            "send_report",
            "client_reject_reason",
            "created_at",
            # prepared_by anchors the КП-owning (seller) company and the whole
            # approval chain — the server sets it to the seller building the КП,
            # never the client request body.
            "prepared_by",
        ]

    # The КП-level cost breakdown (charges list + its total) reveals internal
    # overhead/margin structure — seller/admin/superuser only. The buyer sees the
    # final total_incl_vat, never WHY (the two-projection rule).
    # SEC (audit #3): margin_percent (whole-КП markup) and the fx_snapshot/fx_manual
    # cost-conversion rates must be popped for the buyer too — with the visible per-line
    # final_price + discount the buyer could otherwise back out the seller's landed cost
    # (the exact datum item-level redaction + the FX-stripped PDF, PR #269, hide). The
    # item serializer already redacts item margin_percent; the quote level lagged behind.
    _SELLER_ONLY_FIELDS = (
        "charges",
        "charges_total",
        "margin_percent",
        "fx_snapshot",
        "fx_manual",
        "fx_rates",
        # The public no-login link grants client-projection access; only the КП-owning seller
        # needs it (to copy/revoke the link on the post-send panel). Never hand it to the buyer.
        "public_access_token",
    )

    def _can_see_costs(self, quote) -> bool:
        # Per-quote (C1) cost/margin gate, asked once per response.
        return sees_costs(self.context, quote)

    # Внутренняя кухня одобрения КП директором (C1-G-5): решение, комментарий и каналы — сотрудникам своей компании,
    # не покупателю. ИСХ-номер не скрываем: он печатается на КП, которое уходит клиенту.
    _STAFF_ONLY_FIELDS = (
        "director_decision",
        "director_comment",
        "send_channels",
        "send_report",
        "channel_availability",
        "mail_documents",
        "can_send",
        "send_who_can",
        "partner_price_until",
        "client_decision",
        "can_record_client_decision",
        "can_withdraw",
        "can_revise_before_send",
        "withdrawn",
        "client_link",
        "client_reject_reason",
    )

    def _is_staff(self) -> bool:
        cached = getattr(self, "_staff_cache", None)
        if cached is None:
            from accounts.services.permissions import sees_all_deals

            user = getattr(self.context.get("request"), "user", None)
            cached = self._staff_cache = bool(user and sees_all_deals(user))
        return cached

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # QuoteItem → its .quote; Quote → itself.
        if not self._can_see_costs(getattr(instance, "quote", instance)):
            for field_name in self._SELLER_ONLY_FIELDS:
                data.pop(field_name, None)
        if not self._is_staff():
            for field_name in self._STAFF_ONLY_FIELDS:
                data.pop(field_name, None)
        return data
