"""Схемы запросов и ответов «Расчёта по заявке» (D2-1, `crm.views.calc`). Ответы собирает `crm.services.calculation`
словарями; сериализаторы ниже — их явная схема для OpenAPI (`/api/v1/calc/*`) и проверка тел запросов."""

from decimal import Decimal

from rest_framework import serializers

from catalog.item_ref import ItemRefSerializer
from core.quantity import QuantityField

from .request_files import RequestFileSerializer

ZONES = ("goods", "services", "payment_terms")
LINE_ZONES = ("goods", "services")
LINE_KINDS = ("goods", "goods_to_order", "service")
#: Тип строки без карточки и карточки каталога: товар или услуга.
ITEM_KINDS = ("goods", "service")
VISA_STATES = ("none", "waiting", "done")
CRM_WAIT_STATES = ("requested", "pending_confirmation", "conflict", "held", "unverified", "no_contact")
CRM_WAIT_HELP = (
    "Заявка без задания расчёта ждёт не резолюции, а клиента CRM (IMP-2E): `requested` — клиента заводят, "
    "`pending_confirmation` — менеджер CRM подтверждает похожего, `conflict` — найденный клиент занят другой компанией, "
    "`held` / `unverified` — связь ждёт сверки сотрудником, `no_contact` — запрашивать не у кого (нет e-mail). null — "
    "ждёт резолюции или у заявки есть задание"
)
CALC_STATES = ("not_started", "in_progress", "returned", "at_director", "rejected", "approved")
READY_BLOCKERS = ("not_started", "not_in_calculation", "not_draft", "no_lines", "visas_missing")
#: Кто отклонил КП (D26G-3): клиент (кабинет, бот, офлайн) или директор в EDS.
QUOTE_LIFECYCLE = ("sent", "accepted", "expired", "closed")
REJECTED_BY = ("client", "director")


class CalcDealSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField(allow_null=True, help_text="Номер заявки или проекта (`Deal.number`, ERP-09)")
    request_number = serializers.CharField(
        allow_null=True,
        required=False,
        help_text="Номер заявки (`RQ-…`); у проекта и закрытой сделки номер заявки сохраняется",
    )
    title = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    stage_code = serializers.CharField()
    client_name = serializers.CharField(allow_null=True)
    manager_name = serializers.CharField(allow_null=True)
    is_test = serializers.BooleanField(
        required=False, help_text="ТЕСТ-2: заявка тестовой компании; приходит только при `?test=all`"
    )


class CalcAssigneeSerializer(serializers.Serializer):
    crm_user_id = serializers.IntegerField()
    zone = serializers.ChoiceField(choices=ZONES)
    name = serializers.CharField(allow_null=True)


class CalcPersonSerializer(serializers.Serializer):
    """Кто может: имя и должность, без почты и телефона (правило ACCESS-HINT)."""

    name = serializers.CharField()
    position = serializers.CharField(allow_null=True)
    assign = serializers.BooleanField(
        required=False, help_text="`true` — не держит право, а может его назначить (права не держит никто)"
    )


class CalcZoneStateSerializer(serializers.Serializer):
    """RESP-CALC: зона виз расчёта — кто её ведёт, может ли действовать сотрудник и кто может."""

    zone = serializers.CharField(help_text="goods | services")
    assignee = serializers.CharField(
        allow_null=True, help_text="Назначенный, который может действовать; null — зона свободна"
    )
    free = serializers.BooleanField(help_text="Зона без исполнителя: строки и визу даёт любой держатель права зоны")
    can_act = serializers.BooleanField(help_text="Сотрудник может править строки и ставить визу в зоне")
    who_can = CalcPersonSerializer(many=True)
    awaits_executor = serializers.BooleanField(
        required=False,
        help_text="ZONE-EXEC-1: заявка в расчёте, зона нужна, исполнителя, который может действовать, нет, расчёт зоны не "
        "подтверждён",
    )
    can_take = serializers.BooleanField(required=False, help_text="ZONE-EXEC-1: сотруднику доступно «Взять расчёт»")
    can_assign = serializers.BooleanField(
        required=False, help_text="ZONE-EXEC-1: сотруднику доступно «Назначить исполнителя»"
    )


class CalcVisaStatesSerializer(serializers.Serializer):
    stock = serializers.ChoiceField(choices=VISA_STATES)
    supply = serializers.ChoiceField(choices=VISA_STATES)
    engineer = serializers.ChoiceField(choices=VISA_STATES)


class CalcMyZoneSerializer(serializers.Serializer):
    zone = serializers.ChoiceField(choices=ZONES)
    kind = serializers.ChoiceField(
        choices=("assigned", "free"),
        help_text="assigned — зона поручена сотруднику, и он может в ней действовать; free — заявка в расчёте, зона нужна "
        "и свободна, право зоны у него по роли",
    )
    can_take = serializers.BooleanField(
        required=False,
        help_text="ZONE-EXEC-1: свободную зону можно взять действием «Взять расчёт» (расчёт зоны не подтверждён, сотрудник "
        "известен CRM)",
    )


class CalcTaskRowSerializer(serializers.Serializer):
    deal = CalcDealSerializer()
    letter_number = serializers.CharField(
        allow_blank=True, help_text="Номер письма с резолюцией; пусто — расчёт без резолюции (РЕЗ-1)"
    )
    due = serializers.DateField(
        help_text="Срок расчёта по резолюции; у заявки без задания расчёта (`waiting`) — день её поступления"
    )
    waiting = serializers.BooleanField(
        required=False,
        help_text="Заявка ещё без задания расчёта: ждёт резолюции директора, срока у неё нет (`due` — день поступления)",
    )
    crm_wait = serializers.ChoiceField(
        choices=CRM_WAIT_STATES, required=False, allow_null=True, help_text=CRM_WAIT_HELP
    )
    state = serializers.ChoiceField(choices=CALC_STATES)
    rejected_by = serializers.ChoiceField(
        choices=REJECTED_BY, allow_null=True, help_text="Кто отклонил КП при `state = rejected`; иначе null"
    )
    reject_reason = serializers.CharField(
        allow_null=True, help_text="Причина клиента или комментарий директора при `state = rejected`"
    )
    lines = serializers.IntegerField()
    visas = CalcVisaStatesSerializer()
    assignees = CalcAssigneeSerializer(many=True)
    my_zones = CalcMyZoneSerializer(
        many=True,
        required=False,
        help_text="RESP-CALC-HOME: зоны, которые ведёт сам сотрудник (исполнитель, который может действовать, или держатель права свободной нужной зоны); только при `mine=1`. Пусто — заявка «моя» только как ответственного",
    )
    crm_client_id = serializers.IntegerField(
        required=False, allow_null=True, help_text="ЗАЯВ-1: клиент CRM компании заявки; только при `state`"
    )


class CalcOrphanSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="Идентификатор заявки (`/calc/<id>/executor/`)")
    number = serializers.CharField(help_text="Номер заявки (ЗВ-…)")
    title = serializers.CharField()
    former = serializers.CharField(allow_null=True, help_text="Прежний исполнитель: отключён или служебная запись")
    former_crm_user_id = serializers.IntegerField(
        allow_null=True, help_text="Он же в CRM: по нему строки собираются в группу человека"
    )


class CalcTaskListSerializer(serializers.Serializer):
    results = CalcTaskRowSerializer(many=True)
    count = serializers.IntegerField(required=False, help_text="ЗАЯВ-1: всего подходящих заявок; только при `state`")
    orphans = CalcOrphanSerializer(
        many=True, required=False, help_text="Только при `with=orphans`: то же, что `/calc/orphans/`"
    )


class CalcDealRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField(allow_null=True, help_text="Номер заявки или проекта (`Deal.number`, ERP-09)")
    created_at = serializers.DateTimeField()
    stage_code = serializers.CharField()


class CalcDealRefListSerializer(serializers.Serializer):
    results = CalcDealRefSerializer(many=True)


class CalcTaskBriefSerializer(serializers.Serializer):
    letter_number = serializers.CharField(
        allow_blank=True, help_text="Номер письма с резолюцией; пусто — расчёт без резолюции (РЕЗ-1)"
    )
    letter_subject = serializers.CharField(allow_blank=True)
    resolution_text = serializers.CharField(allow_blank=True)
    decided_at = serializers.DateTimeField()
    decided_by_name = serializers.CharField(allow_null=True)
    due = serializers.DateField()
    min_margin_pct = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    assignees = CalcAssigneeSerializer(many=True)
    zones = CalcZoneStateSerializer(many=True, required=False)


class RequestIntakeSerializer(serializers.Serializer):
    """РЕЗ-1: что будет с заявкой сотрудника — его форма «Создать заявку» говорит по этому."""

    mode = serializers.ChoiceField(choices=["always", "never"], help_text="Резолюция перед расчётом")
    ready = serializers.BooleanField(
        help_text="Расчёт может встать на самого сотрудника (иначе заявка идёт на резолюцию)"
    )
    reason = serializers.ChoiceField(
        choices=["no_crm_mapping", "inactive"], allow_null=True, help_text="Почему расчёт на сотрудника не встанет"
    )


class CalcRequestItemSerializer(serializers.Serializer):
    text = serializers.CharField(allow_blank=True, help_text="Строка заявки как написана")
    quantity = serializers.DecimalField(max_digits=18, decimal_places=3, allow_null=True)
    unit = serializers.CharField(allow_blank=True)


class CalcRequestSerializer(serializers.Serializer):
    text = serializers.CharField(allow_blank=True)
    crm_client_id = serializers.IntegerField(
        allow_null=True, required=False, help_text="ЗАЯВ-1: клиент CRM компании заявки — для «Создать по образцу»"
    )
    lines = serializers.IntegerField()
    items = CalcRequestItemSerializer(many=True, help_text="Строки заявки как написаны: текст, количество, единица")
    files = RequestFileSerializer(many=True, help_text="Файлы заявки клиента (СЦ-10)")
    files_pending = serializers.BooleanField(
        help_text="РЕЗ-1: файл письма клиента ещё загружается (расчёт без резолюции)"
    )


class CalcTermsSerializer(serializers.Serializer):
    """Условия КП, которые видит клиент (FR-16): оплата, срок действия, срок поставки."""

    payment_terms = serializers.CharField(allow_null=True, help_text="Условия оплаты; новый КП — из настроек компании")
    valid_until = serializers.DateField(allow_null=True, help_text="КП действует до")
    delivery_days = serializers.IntegerField(
        allow_null=True, help_text="Срок поставки КП, дней; null — максимум по строкам (`delivery_days_lines`)"
    )
    delivery_days_lines = serializers.IntegerField(help_text="Максимальный срок строк-товаров, дней")
    delivery_note = serializers.CharField(allow_null=True, help_text="Уточнение по срокам («в наличии», «под заказ»)")
    cover_text = serializers.DictField(
        child=serializers.CharField(allow_blank=True),
        help_text="Сопроводительный текст КП по языкам {ru, uz, en}: что напечатается (текст вида «КП» или правка этого КП)",
    )
    cover_text_edited = serializers.ListField(
        child=serializers.CharField(),
        help_text="Языки, где текст этого КП правили; для остальных берётся шаблон вида «КП»",
    )


class CalcTermsPatchSerializer(serializers.Serializer):
    payment_terms = serializers.CharField(max_length=255, allow_blank=True, required=False)
    valid_until = serializers.DateField(allow_null=True, required=False)
    delivery_days = serializers.IntegerField(min_value=0, max_value=3650, allow_null=True, required=False)
    delivery_note = serializers.CharField(max_length=255, allow_blank=True, required=False)
    cover_text = serializers.DictField(
        child=serializers.CharField(allow_blank=True, max_length=2000),
        required=False,
        help_text="Правка сопроводительного текста этого КП по языкам; пустой текст возвращает язык к шаблону вида «КП»",
    )


class CalcQuoteSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    version = serializers.IntegerField()
    number = serializers.CharField(allow_null=True)
    state = serializers.ChoiceField(choices=CALC_STATES)
    quote_state = serializers.ChoiceField(
        choices=QUOTE_LIFECYCLE,
        allow_null=True,
        help_text="Состояние одобренного КП после отправки клиенту (`state = approved`); пока не отправлено — null",
    )
    director_comment = serializers.CharField(allow_null=True)
    rejected_by = serializers.ChoiceField(
        choices=REJECTED_BY, allow_null=True, help_text="Кто отклонил КП при `state = rejected`; иначе null"
    )
    reject_reason = serializers.CharField(
        allow_null=True, help_text="Причина клиента или комментарий директора при `state = rejected`"
    )
    can_revise = serializers.BooleanField(
        help_text=(
            "Клиент отклонил КП, заявка в расчёте и у сотрудника право `quote.build`: доступны «Новая версия КП» "
            "(`POST /calc/<deal_id>/new-version/`) и «Отказ по заявке» (`POST /calc/<deal_id>/lost/`)"
        )
    )
    who_can_revise = CalcPersonSerializer(
        many=True, required=False, help_text="RESP-CALC: права `quote.build` нет — кто может «Новая версия КП»"
    )
    can_revise_before_send = serializers.BooleanField(
        help_text=(
            "КП одобрено, клиенту не уходило, заявка в расчёте, у сотрудника право `quote.build`: доступно «Исправить» "
            "(`POST /calc/<deal_id>/revise/`)"
        )
    )
    vat_rate = serializers.DecimalField(max_digits=5, decimal_places=2)
    terms = CalcTermsSerializer()


class CalcStockSerializer(serializers.Serializer):
    on_hand = QuantityField(allow_null=True, help_text="На складе всего; null — у строки нет карточки каталога")
    free = QuantityField(allow_null=True, help_text="Свободно: остаток минус резервы всех проектов (D2-2)")
    cell = serializers.CharField(allow_null=True, help_text="Ячейка с наибольшим остатком (D2-2)")
    reserved = QuantityField(allow_null=True, help_text="Зарезервировано за этой строкой (D2-2)")


class CalcSupplierSerializer(serializers.Serializer):
    name = serializers.CharField()
    lead_days = serializers.IntegerField(allow_null=True)
    min_order_qty = serializers.IntegerField()
    price_valid_until = serializers.DateField(allow_null=True)
    offer_price = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    offer_currency = serializers.CharField(allow_null=True)


class CalcVisaSerializer(serializers.Serializer):
    by = serializers.CharField()
    at = serializers.DateTimeField()


class CalcMismatchSerializer(serializers.Serializer):
    """СОПОСТ-1: единица есть и у клиента, и в карточке, а числа разные (предупреждение, не запрет)."""

    unit = serializers.CharField()
    asked = serializers.CharField(help_text="Число(а) в словах клиента")
    card = serializers.CharField(help_text="Число(а) в названии карточки")


class CalcCatalogHintSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    mismatch = CalcMismatchSerializer(many=True)


class CalcPartnerOptionSerializer(serializers.Serializer):
    offer_id = serializers.IntegerField()
    supplier = serializers.CharField()
    price = serializers.DecimalField(max_digits=14, decimal_places=2, help_text="За единицу в валюте строки (по курсу)")
    currency = serializers.CharField()
    price_date = serializers.DateField(help_text="Дата цены: подтверждение или последнее изменение")
    valid_until = serializers.DateField(allow_null=True)
    freshness = serializers.ChoiceField(choices=("ok", "expiring", "stale"))
    chosen = serializers.BooleanField(help_text="Эта цена стоит в закупке строки")
    fit_reason = serializers.ChoiceField(
        choices=("FUTURE_START", "EXPIRES_BEFORE_QUOTE", "BELOW_MOQ", "NOT_ENOUGH_STOCK", "BASIS_MISMATCH"),
        allow_null=True,
        required=False,
        help_text="ЦЕНА-П: почему цена не подходит строке (автовыбор её не берёт); null — подходит",
    )


class CalcPartnerExpiredSerializer(serializers.Serializer):
    supplier = serializers.CharField()
    valid_until = serializers.DateField()


class CalcPartnerPriceSerializer(serializers.Serializer):
    source = CalcPartnerOptionSerializer(
        allow_null=True, help_text="Цена партнёра, по которой взята закупка; null — закупку ввели руками или её нет"
    )
    options = CalcPartnerOptionSerializer(many=True, help_text="Короткий список действующих цен, от дешёвой")
    expired = CalcPartnerExpiredSerializer(
        allow_null=True, help_text="Последняя истёкшая цена, когда действующих нет (молча не берётся)"
    )
    can_request = serializers.BooleanField(help_text="Действующей цены нет — предложить «Запросить цену»")


class CalcLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    position = serializers.IntegerField()
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)
    product_id = serializers.IntegerField(allow_null=True)
    product_name = serializers.CharField(allow_null=True)
    product_draft = serializers.BooleanField(help_text="Карточка строки — черновик каталога (ADR-0027)")
    catalog_hint = CalcCatalogHintSerializer(
        allow_null=True, help_text="СЦ-10: похожая карточка каталога — «Выбрать» или «Новая позиция»; иначе null"
    )
    match_mismatch = CalcMismatchSerializer(
        many=True, help_text="СОПОСТ-1: числа с единицами в словах клиента и в карточке расходятся; пусто — совпали"
    )
    item = ItemRefSerializer(
        allow_null=True, help_text="Позиция каталога строки (ЕД-4); null — раздел или строка без карточки"
    )
    kind = serializers.ChoiceField(choices=LINE_KINDS)
    zone = serializers.ChoiceField(choices=LINE_ZONES)
    quantity = QuantityField()
    unit = serializers.CharField(allow_blank=True)
    unit_code = serializers.CharField(
        allow_null=True, help_text="Код единицы справочника; null — единица текстом (строка до ADR-0027)"
    )
    stock = CalcStockSerializer()
    supplier = CalcSupplierSerializer(allow_null=True)
    partner_price = CalcPartnerPriceSerializer(
        allow_null=True,
        help_text="РАСЧ-1: источник закупки и выбор цены партнёра; null — услуга, строка без карточки или нет права",
    )
    lead_days = serializers.IntegerField(allow_null=True)
    purchase_price = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    purchase_currency = serializers.CharField(allow_null=True)
    crew_rate = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    crew_days = serializers.DecimalField(max_digits=6, decimal_places=1, allow_null=True)
    cost = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    allocated_cost = serializers.DecimalField(
        max_digits=14, decimal_places=2, allow_null=True, help_text="Расходы «в цене» на единицу (РАСЧ-3 (2))."
    )
    full_cost = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        allow_null=True,
        help_text="Полная себестоимость единицы = cost + allocated_cost.",
    )
    client_price = serializers.DecimalField(max_digits=14, decimal_places=2)
    price_mode = serializers.ChoiceField(
        choices=("margin", "manual", "legacy"),
        help_text=(
            "РАСЧ-3: `margin` — цена считается сама от маржи (себестоимость / (1 − маржа), округление вверх); "
            "`manual` — цену ввёл человек, она не пересчитывается; `legacy` — строка до РАСЧ-3, цена не меняется сама"
        ),
    )
    margin_target_pct = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        allow_null=True,
        help_text="РАСЧ-3: маржа строки «от маржи» (своя или целевая компании) и «вернуть N %» у ручной цены; null — у строки до РАСЧ-3",
    )
    markup_pct = serializers.DecimalField(max_digits=7, decimal_places=1, allow_null=True)
    margin_pct = serializers.DecimalField(max_digits=7, decimal_places=1, allow_null=True)
    margin_below = serializers.BooleanField()
    visa = CalcVisaSerializer(allow_null=True)
    group = serializers.ChoiceField(choices=("stock", "supply", "engineer"))
    can_edit = serializers.BooleanField()


class CalcTotalsSerializer(serializers.Serializer):
    purchase = serializers.DecimalField(max_digits=16, decimal_places=2, allow_null=True)
    client = serializers.DecimalField(max_digits=16, decimal_places=2)
    markup_pct = serializers.DecimalField(max_digits=7, decimal_places=1, allow_null=True)
    margin_pct = serializers.DecimalField(max_digits=7, decimal_places=1, allow_null=True)
    deal_margin_pct = serializers.DecimalField(
        max_digits=7,
        decimal_places=2,
        allow_null=True,
        help_text="РАСЧ-3 (3): маржа сделки после всех расходов, % вниз до 0,1 — по ней проверяется порог итога",
    )
    threshold_pct = serializers.DecimalField(max_digits=7, decimal_places=1, allow_null=True)
    target_pct = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        allow_null=True,
        help_text="РАСЧ-3: целевая маржа компании, % — по ней строки «от маржи» получают цену",
    )
    rounding_step = serializers.DecimalField(
        max_digits=12,
        decimal_places=0,
        allow_null=True,
        help_text="РАСЧ-3: шаг округления цены вверх, сум; 0 — без округления",
    )
    margin_below = serializers.BooleanField()
    vat_included = serializers.BooleanField()


class CalcVisaGroupSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=VISA_STATES)
    total = serializers.IntegerField()
    signed = serializers.IntegerField()
    by = serializers.ListField(child=serializers.CharField())


class CalcVisaGroupsSerializer(serializers.Serializer):
    stock = CalcVisaGroupSerializer()
    supply = CalcVisaGroupSerializer()
    engineer = CalcVisaGroupSerializer()


class CalcReadySerializer(serializers.Serializer):
    allowed = serializers.BooleanField()
    blocker = serializers.ChoiceField(choices=READY_BLOCKERS, allow_null=True)
    missing = serializers.IntegerField()


class CalcRightsSerializer(serializers.Serializer):
    goods = serializers.BooleanField()
    services = serializers.BooleanField()
    build = serializers.BooleanField()
    cost = serializers.BooleanField()
    stock = serializers.BooleanField(help_text="Резервы и запросы цены у поставщиков (`supply.manage`, D2-2)")


class CalcCloseStateSerializer(serializers.Serializer):
    allowed = serializers.BooleanField(
        help_text="Заявку можно закрыть: до проекта и по праву ответственного или `deal.manage`"
    )
    quote_sent = serializers.BooleanField(
        help_text="КП уже было у клиента: допустимы только причины с `allowed_after_quote_sent`"
    )
    reason = serializers.CharField(
        allow_null=True, help_text="Код причины закрытия, если заявка закрыта через «Закрыть заявку»"
    )
    comment = serializers.CharField(allow_null=True)


class CalcRequestContactSerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField(allow_null=True)
    is_archived = serializers.BooleanField(help_text="Контакт удалён (в архиве): КП ему не уходит, нужен другой")
    company_id = serializers.IntegerField(allow_null=True, help_text="Компания заявки: люди для выбора — её")
    can_change = serializers.BooleanField(help_text="Ответственный заявки или держатель `deal.manage`")


class CalcContactInSerializer(serializers.Serializer):
    contact_id = serializers.IntegerField(help_text="Активный человек компании заявки")


class CalcExecutorSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class CalcExecutorOptionSerializer(CalcExecutorSerializer):
    position = serializers.CharField(allow_null=True)
    current = serializers.BooleanField(help_text="Сейчас исполнитель заявки")
    crm_user_id = serializers.IntegerField(allow_null=True, help_text="Тот же сотрудник в CRM (RESP-3b)")


class CalcExecutorOptionListSerializer(serializers.Serializer):
    results = CalcExecutorOptionSerializer(many=True)


class CalcOrphanListSerializer(serializers.Serializer):
    results = CalcOrphanSerializer(many=True)


class CalcExecutorInSerializer(serializers.Serializer):
    executor = serializers.IntegerField(min_value=1, help_text="Сотрудник, на которого оформляется заявка")


class CalcWaitingHolderSerializer(serializers.Serializer):
    crm_user_id = serializers.IntegerField()
    name = serializers.CharField(allow_null=True)
    zone = serializers.CharField(help_text="goods | services")


class CalcWaitingSerializer(serializers.Serializer):
    """«Сейчас ждём» (REQ-WAITING): шаг, который держит не ответственный заявки."""

    step = serializers.CharField(
        help_text="resolution — ждёт резолюции директора; calc — визы строк у исполнителей зон; quote_approval — КП у директора",
    )
    holders = CalcWaitingHolderSerializer(
        many=True,
        help_text="Исполнители зон, чьих виз нет; на шагах `resolution` и `quote_approval` пусто (человек в EDS)",
    )
    missing_zones = serializers.ListField(
        child=serializers.CharField(),
        help_text="Зоны со строками без визы, у которых нет исполнителя с учётной записью",
    )
    since = serializers.DateTimeField(allow_null=True, help_text="С какого момента шаг у держателя")
    last_reminded_at = serializers.DateTimeField(allow_null=True)
    remind_available_at = serializers.DateTimeField(
        allow_null=True, help_text="Когда можно напомнить снова (не чаще раза в час на шаг); `null` — можно сейчас"
    )
    remindable = serializers.BooleanField(
        help_text="Кнопка «Напомнить» есть: сотрудник — ответственный заявки и есть кому напоминать; час после прошлого — по `remind_available_at`"
    )


class CalcZoneExecutorInSerializer(serializers.Serializer):
    executor = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
        help_text="Кого назначить (`deal.assign`); пусто — «Взять расчёт» самому",
    )


class CalcZoneCandidateSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class CalcZoneCandidateListSerializer(serializers.Serializer):
    results = CalcZoneCandidateSerializer(many=True)


class CalcRemindedSerializer(serializers.Serializer):
    reminded_at = serializers.DateTimeField()


class CalcRequestCardSerializer(serializers.Serializer):
    deal = CalcDealSerializer()
    has_task = serializers.BooleanField(help_text="У заявки есть задание расчёта (иначе — черновик из передачи лида)")
    request = CalcRequestSerializer()
    crm_wait = serializers.ChoiceField(
        choices=CRM_WAIT_STATES, required=False, allow_null=True, help_text=CRM_WAIT_HELP
    )
    close = CalcCloseStateSerializer()
    waiting = CalcWaitingSerializer(allow_null=True)
    contact = CalcRequestContactSerializer(allow_null=True, required=False)
    executor = CalcExecutorSerializer(
        allow_null=True,
        help_text="Исполнитель заявки (`deal.manager`): его имя, телефон и почта печатаются в КП",
    )
    can_hand_over = serializers.BooleanField(
        help_text="Заявку можно передать коллеге: открыта, и у сотрудника право ответственного или `deal.manage`"
    )


class CalcCloseInSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=50, help_text="Код причины из справочника `request-close-reasons`")
    comment = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class CalcCloseReasonSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.DictField(child=serializers.CharField(allow_blank=True), help_text="Названия ru, uz, en")
    requires_comment = serializers.BooleanField()
    allowed_after_quote_sent = serializers.BooleanField()
    preselect_after_client_rejection = serializers.BooleanField(
        help_text="Выбрана заранее в «Закрыть заявку» после отказа клиента от КП"
    )


class CalcCloseReasonListSerializer(serializers.Serializer):
    results = CalcCloseReasonSerializer(many=True)


class CalcSheetSerializer(serializers.Serializer):
    deal = CalcDealSerializer()
    task = CalcTaskBriefSerializer()
    request = CalcRequestSerializer()
    quote = CalcQuoteSerializer(allow_null=True)
    lines = CalcLineSerializer(many=True)
    totals = CalcTotalsSerializer()
    visas = CalcVisaGroupsSerializer()
    ready = CalcReadySerializer()
    close = CalcCloseStateSerializer()
    waiting = CalcWaitingSerializer(allow_null=True)
    rights = CalcRightsSerializer()


class CalcLinesCreatedSerializer(CalcSheetSerializer):
    created = serializers.ListField(child=serializers.IntegerField())


# ── запросы ────────────────────────────────────────────────────────────────────────────────────────────────────────


class CalcLineInSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    quantity = QuantityField(min_value=Decimal("0.001"), max_value=Decimal("1000000"), required=False, default=1)
    unit = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    unit_code = serializers.CharField(max_length=16, allow_blank=True, required=False, default="")
    kind = serializers.ChoiceField(choices=ITEM_KINDS, required=False, default="goods")
    product_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    article = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    note = serializers.CharField(max_length=1000, allow_blank=True, required=False, default="")


class CalcLinesInSerializer(serializers.Serializer):
    lines = CalcLineInSerializer(many=True, allow_empty=False)
    import_id = serializers.UUIDField(
        required=False,
        allow_null=True,
        default=None,
        help_text="ИМП-1б-2: импорт реестра EDS, с которого строки добавлены («Разобрать заявку»); по нему публикуется erp.import.applied",
    )


class CalcLinePatchSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=500, required=False)
    quantity = QuantityField(min_value=Decimal("0.001"), max_value=Decimal("1000000"), required=False)
    unit = serializers.CharField(max_length=32, allow_blank=True, required=False)
    unit_code = serializers.CharField(
        max_length=16, required=False, help_text="Единица из справочника (ADR-0027 п. 10): код UN/ECE Rec 20"
    )
    lead_days = serializers.IntegerField(min_value=0, max_value=3650, required=False, allow_null=True)
    purchase_price = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0, required=False)
    purchase_currency = serializers.CharField(max_length=3, min_length=3, required=False)
    offer_id = serializers.IntegerField(
        min_value=1,
        required=False,
        help_text="РАСЧ-1: закупка по выбранной действующей цене партнёра из списка строки (цена в валюте строки по курсу)",
    )
    crew_rate = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0, required=False, allow_null=True)
    crew_days = serializers.DecimalField(max_digits=6, decimal_places=1, min_value=0, required=False, allow_null=True)
    client_price = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=0,
        required=False,
        help_text="Цена клиенту без НДС за единицу: хранится как введена, наценка строки — производная (D26G-5)",
    )
    markup_pct = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=500,
        required=False,
        help_text="Наценка строки, %: цена клиенту считается из неё и округляется до сума (D26G-5)",
    )
    margin_pct = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=95,
        required=False,
        help_text="РАСЧ-3: своя маржа строки, % на цену; строка остаётся «от маржи» и считается сама",
    )
    price_mode = serializers.ChoiceField(
        choices=("margin",),
        required=False,
        help_text="РАСЧ-3: `margin` — «вернуть N %»: цена снова считается от маржи (ручная цена снимается)",
    )
    product_id = serializers.IntegerField(required=False, allow_null=True)
    kind = serializers.ChoiceField(choices=ITEM_KINDS, required=False)

    def validate(self, attrs):
        if "client_price" in attrs and "markup_pct" in attrs:
            raise serializers.ValidationError({"markup_pct": ["PRICE_OR_MARKUP"]})
        pricing = [key for key in ("client_price", "markup_pct", "margin_pct", "price_mode") if key in attrs]
        if len(pricing) > 1:
            raise serializers.ValidationError({pricing[1]: ["ONE_PRICE_INPUT"]})
        return attrs


class CalcWithdrawInSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=2000, help_text="Причина отзыва КП (обязательна)")
    quote_id = serializers.IntegerField(
        help_text="КП, которое отзывают (обязательно): сверка с последней версией заявки, устаревшая карточка — 409"
    )

    def validate_reason(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("REASON_REQUIRED")
        return value


class CalcReviseInSerializer(serializers.Serializer):
    quote_id = serializers.IntegerField(
        help_text="КП, которое правят (обязательно): сверка с последней версией заявки, устаревшая карточка — 409"
    )
    reason = serializers.CharField(
        max_length=2000, required=False, allow_blank=True, help_text="Что меняем (необязательно, внутренняя правка)"
    )


class CalcLostInSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000, help_text="Причина отказа по заявке (обязательна)")

    def validate_reason(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("REASON_REQUIRED")
        return value


class CalcParseInSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=20000, allow_blank=True, required=False, default="")
    # План 1.1: файл заявки — Word, Excel, PDF, изображение или текст; модель разбирает его в предложение строк.
    file = serializers.FileField(required=False, help_text="docx, xlsx, xls, pdf, png, jpg, csv, txt — до 10 МБ")


class CalcJobSerializer(serializers.Serializer):
    task_id = serializers.CharField()
    running = serializers.BooleanField(required=False, help_text="Это задание уже шло: повторный запрос вернул его же")
    import_id = serializers.CharField(
        required=False, allow_null=True, help_text="Импорт реестра, под которым идёт это задание (если был передан)"
    )


class CalcParseRequestFileStateSerializer(serializers.Serializer):
    running = serializers.BooleanField()
    state = serializers.ChoiceField(
        choices=["running", "done", "failed", "lost"],
        required=False,
        allow_null=True,
        help_text="Итог последнего задания: идёт / готово / упало / потеряно (не готово и старше предела)",
    )
    task_id = serializers.CharField(required=False, allow_null=True)
    import_id = serializers.CharField(required=False, allow_null=True)


class CalcCatalogItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    article = serializers.CharField(allow_blank=True)
    kind = serializers.ChoiceField(choices=ITEM_KINDS)
    on_hand = QuantityField()
    supplier_name = serializers.CharField(allow_null=True)
    lead_days = serializers.IntegerField(allow_null=True)
    mismatch = CalcMismatchSerializer(many=True, help_text="Пусто, если слова клиента (`asked`) не заданы или совпали")


class CalcCatalogSerializer(serializers.Serializer):
    results = CalcCatalogItemSerializer(many=True)


class CalcErrorSerializer(serializers.Serializer):
    detail = serializers.CharField()
    missing = serializers.IntegerField(required=False)
    zone = serializers.CharField(required=False)
    executor = serializers.CharField(required=False, help_text="409 `ZONE_TAKEN`: имя исполнителя зоны")
    reason = serializers.CharField(
        required=False, help_text="RESP-CALC: код отказа словами для экрана (нижний регистр)"
    )
    who_can = CalcPersonSerializer(many=True, required=False, help_text="403: кто может это сделать — имя и должность")
    stage = serializers.CharField(required=False)
    available_at = serializers.DateTimeField(required=False, help_text="429: когда можно напомнить снова")
    retry_after_seconds = serializers.IntegerField(required=False)


class CalcPreviousSerializer(serializers.Serializer):
    """План 1.5: прошлый расчёт того же клиента — основа «Как в прошлой заявке»."""

    deal_id = serializers.IntegerField()
    number = serializers.CharField(help_text="Номер прошлой заявки (ЗВ-…)")
    title = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    lines = serializers.IntegerField(help_text="Сколько строк скопируется")
    names = serializers.ListField(child=serializers.CharField(allow_blank=True), help_text="Первые три позиции")


class CalcPreviousListSerializer(serializers.Serializer):
    results = CalcPreviousSerializer(many=True)


class CalcCopyInSerializer(serializers.Serializer):
    from_deal_id = serializers.IntegerField(min_value=1, help_text="Прошлая заявка того же клиента")


class CalcCopyResultSerializer(CalcLinesCreatedSerializer):
    skipped = serializers.IntegerField(help_text="Строки чужой зоны (товары или услуги): их добавит коллега")
