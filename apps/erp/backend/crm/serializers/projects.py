"""Схемы проектов (D2-5, SPEC-v3 §7.3): список и карточка «Все проекты» и входные тела действий по договору и акту.

Ответы собирает `crm/services/projects.py` словарями; здесь — явные схемы для OpenAPI (drf-spectacular) и проверка
формы ответа. Слова статусов — SPEC-v3 §2.4 (а не коды ERP): договор — `contract_flow.V3_STATUS`, счёт — `invoice_word`,
акт — `act_word`.
"""

from drf_spectacular.utils import extend_schema_field
from parties.do_not_work import DoNotWorkFacts
from rest_framework import serializers

from core.quantity import QuantityField
from crm.serializers.billing import ActSerializer, ContractSerializer
from crm.serializers.client_receives import ProjectClientReceivesSerializer
from crm.serializers.document_links import DocumentClientLinksSerializer
from crm.serializers.letter_mail import LetterMailSerializer

CAN_REQUEST_SIGNING_HELP = "Состояние документа позволяет «На подпись» (права — отдельно)"
SIGNING_REFUSAL_HELP = (
    "Почему «На подпись» сейчас откажет — код отказа (`NOT_ISSUED`, `ALREADY_REQUESTED`, `ALREADY_SIGNED`, "
    "`DOCUMENT_CLOSED`, `NO_NUMBER`, `CONTRACT_REMARK_OPEN`, `AGREED_EDITION_OUTSIDE`, `SIGNED_BY_US`); пусто — не откажет"
)
CONTRACT_WORDS = ["project", "client_agreed", "issued_at_operator", "signed", "rejected", "cancelled"]
INVOICE_WORDS = ["to_issue", "issued", "partial", "paid", "overdue", "cancelled"]
ACT_WORDS = ["project", "returned", "issued", "signed", "cancelled"]
STEPS = ["CONTRACT", "PAYMENT", "DONE"]
CLIENT_STATUSES = [
    "contract_review",
    "contract_signing",
    "awaiting_payment",
    "fulfilling",
    "awaiting_acceptance",
    "done",
]
PROBLEMS = ["no_contract", "contract_rejected", "act_returned", "invoice_overdue"]
CONTRACT_ACTIONS = ["send_to_client", "client_agreed", "reject", "revise", "mark_issued", "attach_scan"]
#: ДП-1: «Отметить: подписан» заметкой — отдельный список: у прежних действий схема не меняется (новое значение enum ломает ответ).
CONTRACT_SIGNING_ACTIONS = ["mark_signed"]
#: ДОК-10: действия договора по шаблону, доступные сейчас (отдельный список — у прежних действий схема не меняется).
CONTRACT_TEMPLATE_ACTIONS = ["sign_ours", "request_deviation", "decide_deviation"]
ACT_ACTIONS = ["attach_scan", "return", "reissue"]
ACT_BLOCKERS = ["no_invoice", "act_exists", "forbidden"]
JOURNAL_DOCUMENTS = ["contract", "act", "invoice", "quote", "project"]


class ProjectMoneySerializer(serializers.Serializer):
    amount = serializers.CharField(help_text="Сумма строкой с двумя знаками, `-?\\d+\\.\\d{2}`")
    currency = serializers.CharField(help_text="Код валюты, три заглавные буквы")


class PersonSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    position = serializers.CharField(
        allow_null=True, required=False, help_text="WAY-1b: должность (в «кто может»); `null` — не указана"
    )
    assign = serializers.BooleanField(
        required=False, help_text="`true` — не держит право, а может его назначить (права не держит никто)"
    )


class RefusalPersonSerializer(serializers.Serializer):
    """WAY-1b: кто может — имя и должность, без почты, телефона и идентификатора."""

    name = serializers.CharField()
    position = serializers.CharField(allow_null=True, required=False)
    assign = serializers.BooleanField(
        required=False, help_text="`true` — не держит право, а может его назначить (права не держит никто)"
    )


class QuoteRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField(allow_blank=True)
    status = serializers.CharField(help_text="Всегда `accepted`: КП проекта принято клиентом")
    version = serializers.IntegerField()


class ContractRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=CONTRACT_WORDS)
    sent_to_client = serializers.BooleanField(help_text="Проект ушёл клиенту на согласование и виден ему в портале")
    send_blocker_code = serializers.CharField(
        allow_null=True,
        required=False,
        help_text=(
            "Х-1: пока проект не ушёл клиенту — код причины, по которой его нельзя отправить (визы маршрута подписи); "
            "`null` — ничего не мешает (визы Х-1 и правила шаблона ДОК-10 — одна проверка). Открытое множество кодов: "
            "см. `send_blocker.code`. Слова и роли — `send_blocker` карточки"
        ),
    )
    signing_state = serializers.ChoiceField(
        choices=["visas", "on_signature", "signed"],
        allow_null=True,
        required=False,
        help_text=(
            "ДОГОВОР-ПОДПИСЬ: шаг пути подписи нашей стороны по этой редакции, из запроса подписи и его виз — `visas` (визы "
            "маршрута ещё собираются), `on_signature` (визы собраны, ждём подписи уполномоченного), `signed` (подписал), "
            "`null` — запроса нет (черновик); «На подпись» повторно не предлагают"
        ),
    )
    our_turn = serializers.ChoiceField(
        choices=["answer_remarks", "new_edition"],
        allow_null=True,
        required=False,
        help_text="Клиент высказался и ход за нами: замечания без ответа или редакция клиента принята и нужна новая",
    )
    our_turn_mine = serializers.BooleanField(
        required=False,
        help_text="Список проектов: замечания клиента ждут ответа именно этого сотрудника (те же люди, что в шапке)",
    )
    signed_by_us = serializers.BooleanField(
        required=False,
        help_text=(
            "КОНТРАКТ-РОЛИ: наша подпись на договоре стоит. До неё «Отметить: подписан» и скан не предлагаются, а сервер "
            "отвечает на них 409 `CONTRACT_OUR_SIGNATURE_REQUIRED`"
        ),
    )


class InvoiceRefSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="Последний не отменённый счёт проекта")
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=INVOICE_WORDS)
    count = serializers.IntegerField(help_text="Сколько не отменённых счетов у проекта")


class ActRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=ACT_WORDS)
    has_scan = serializers.BooleanField(
        help_text="Файл подписанного акта приложен; при `signed` без файла акт принят клиентом в кабинете"
    )
    sent_to_client = serializers.BooleanField(help_text="Акт передан клиенту из окна «Отправка»")


class ProjectDocumentsSerializer(serializers.Serializer):
    quote = QuoteRefSerializer(allow_null=True)
    contract = ContractRefSerializer(allow_null=True)
    invoice = InvoiceRefSerializer(allow_null=True)
    act = ActRefSerializer(allow_null=True)


class ProjectRowSerializer(serializers.Serializer):
    deal_id = serializers.IntegerField(help_text="Сделка ERP")
    number = serializers.CharField(
        help_text="Номер сделки (`Deal.number`), без номера — `D-<id>`; BFF его не составляет"
    )
    request_number = serializers.CharField(
        required=False,
        help_text="Номер заявки (метка заявки схемы нумерации): остаётся у проекта после принятия КП, когда `number` уже номер проекта",
    )
    title = serializers.CharField(allow_blank=True)
    company_id = serializers.IntegerField(allow_null=True)
    company_name = serializers.CharField(allow_blank=True)
    is_test = serializers.BooleanField(
        required=False, help_text="ТЕСТ-2: проект тестовой компании; приходит только при `?test=all`"
    )
    created_at = serializers.DateTimeField()
    step = serializers.ChoiceField(choices=STEPS)
    client_status = serializers.ChoiceField(choices=CLIENT_STATUSES, help_text="Ключ `client-statuses.yaml`")
    total = ProjectMoneySerializer(allow_null=True, help_text="Сумма последнего КП, видимого клиенту, с НДС")
    manager = PersonSerializer(allow_null=True)
    responsible = PersonSerializer(allow_null=True, help_text="Кто ведёт: взявший в работу, иначе менеджер")
    due_date = serializers.DateField(allow_null=True)
    documents = ProjectDocumentsSerializer()
    problems = serializers.ListField(child=serializers.ChoiceField(choices=PROBLEMS))
    act_blocker = serializers.ChoiceField(
        choices=ACT_BLOCKERS,
        allow_null=True,
        help_text="Почему акт выпустить нельзя: нет счёта, акт уже есть, нет права `fulfillment.act`; `null` — можно",
    )
    act_needs_delivery = serializers.BooleanField(
        required=False,
        help_text=(
            "Акт иначе можно выпустить, но товар ещё не доставлен: акт — после доставки или приёмки клиентом (СЦ-9). "
            "Выпуск раньше — 409 `ACT_NOT_DELIVERED`"
        ),
    )


class ProjectWorkSerializer(serializers.Serializer):
    """SRV-LIMITS-2: the project rows «Задачи» of the Platform needs, in one answer."""

    contract = ProjectRowSerializer(many=True, help_text="Проекты на шаге «Договор»")
    payment = ProjectRowSerializer(many=True, help_text="Проекты на шаге «Оплата»")
    claim = ProjectRowSerializer(many=True, help_text="Открытые претензии, которые разбирает смотрящий")
    mine_total = serializers.IntegerField(help_text="Сколько проектов, где смотрящий — менеджер или взявший в работу")


class ProjectPageSerializer(serializers.Serializer):
    count = serializers.IntegerField(help_text="Сколько проектов подошло под фильтры")
    results = ProjectRowSerializer(many=True)


class OnBehalfNoteSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=["phone", "email", "messenger", "in_person", "paper"])
    counterparty_person = serializers.CharField()


class ProjectJournalEntrySerializer(serializers.Serializer):
    at = serializers.DateTimeField()
    code = serializers.CharField(help_text="Код события журнала (`contract.scan_attached`, …); пусто у прежних записей")
    text = serializers.CharField(help_text="Фраза на русском: запасной текст, если у кода нет перевода")
    actor_name = serializers.CharField(allow_null=True)
    document = serializers.ChoiceField(choices=JOURNAL_DOCUMENTS, allow_null=True)
    number = serializers.CharField(allow_null=True)
    reason = serializers.CharField(allow_blank=True, help_text="Причина или заметка к действию")
    subject = serializers.CharField(
        allow_null=True, required=False, help_text="Позиция поставки, по которой решение клиента; у остальных — пусто"
    )
    on_behalf = OnBehalfNoteSerializer(
        allow_null=True,
        required=False,
        help_text="Действие контрагента записал сотрудник (A1, A2 волны 18a): канал и лицо со стороны клиента",
    )


class QuoteCardSerializer(QuoteRefSerializer):
    outgoing_number = serializers.CharField(allow_blank=True)
    valid_until = serializers.DateField(allow_null=True)
    total_excl_vat = ProjectMoneySerializer(
        allow_null=True, help_text="Сумма принятого КП без НДС: Платформа подставляет её в «Выставить счёт»"
    )


class ContractTemplateCardSerializer(serializers.Serializer):
    """Договор по шаблону (ДОК-10): имя и редакция, отступление, путь по фактам. Пусто у договоров прежним путём."""

    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    edition = serializers.IntegerField()
    deviation = serializers.ChoiceField(
        choices=["none", "requested", "approved", "rejected"], help_text="Отступление от шаблона: из фактов договора"
    )
    deviation_text = serializers.CharField(allow_blank=True)
    visas_required = serializers.BooleanField(help_text="Договор идёт по маршруту виз (Х-1) — только с отступлением")
    steps = serializers.ListField(
        child=serializers.DictField(), help_text="Путь: assembled, our_signature, in_cabinet, signed_both"
    )
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=CONTRACT_TEMPLATE_ACTIONS),
        help_text="Что можно сделать СЕЙЧАС этому сотруднику с договором по шаблону",
    )
    sign_ours_blocked = serializers.CharField(
        required=False, allow_blank=True, help_text="Почему «Подписать от компании» ждёт: договор на визах; иначе пусто"
    )


class OnBehalfSourceSerializer(serializers.Serializer):
    """КЛИЕНТ-ЗАМЕЧАНИЯ: запись «со слов клиента»: канал, кто у клиента, когда сообщил и кто из сотрудников записал."""

    source = serializers.ChoiceField(choices=["phone", "email", "messenger", "in_person", "paper"])
    person = serializers.CharField()
    occurred_on = serializers.DateField(allow_null=True)
    recorded_by = serializers.CharField(allow_null=True)


class ContractTermCardSerializer(serializers.Serializer):
    """Срок подписанного договора (ДС-1): считается при подписании из правила компании и шаблона; вручную не вводится."""

    state = serializers.CharField(
        help_text="open — без срока; renews — продлится сам; ends — закончится (отказ или продление соглашением); expired — срок вышел",
    )
    rule = serializers.CharField(help_text="calendar_year / twelve_months / open")
    renewal = serializers.CharField(help_text="auto / by_agreement / none")
    valid_from = serializers.DateField()
    valid_until = serializers.DateField(allow_null=True)
    last_notice_date = serializers.DateField(allow_null=True, help_text="Последний день отказа от продления")
    notice_days = serializers.IntegerField()
    renewals_count = serializers.IntegerField()
    foreign = serializers.BooleanField(help_text="Иностранный контрагент: продление — соглашением, не автоматом")
    declined_by = serializers.CharField(allow_null=True, help_text="company / client; null — отказа нет")
    declined_at = serializers.DateTimeField(allow_null=True)
    declined_on_behalf = OnBehalfSourceSerializer(
        allow_null=True,
        required=False,
        help_text="КЛИЕНТ-ЗАМЕЧАНИЯ: отказ клиента записал сотрудник «со слов»; `null` — отказ из Кабинета или его нет",
    )
    record_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["record_client_decline", "record_client_restore"]),
        required=False,
        help_text="КЛИЕНТ-ЗАМЕЧАНИЯ: что сотрудник может записать со слов клиента сейчас (отказ или возврат продления)",
    )
    template_edition = serializers.IntegerField(
        allow_null=True, help_text="Редакция шаблона, на которой подписан договор"
    )
    newer_edition = serializers.IntegerField(
        allow_null=True, help_text="Есть более новая утверждённая редакция шаблона"
    )
    confidentiality_years = serializers.IntegerField(
        allow_null=True, help_text="NDA: лет тайны после окончания (справка)"
    )
    trade_secret_indefinite = serializers.BooleanField(help_text="NDA: коммерческая тайна — без срока (справка)")
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["decline_renewal", "restore_renewal", "renew", "send_new_edition"]),
        help_text="Что можно сделать СЕЙЧАС этому сотруднику со сроком договора",
    )


class ContractSendBlockerSerializer(serializers.Serializer):
    """Почему проект договора нельзя отправить клиенту: визы Х-1 (ADR-0025), отступление или наша подпись (ДОК-10)."""

    code = serializers.CharField(
        help_text=(
            "Открытое множество (новые причины добавляются без смены контракта): "
            "visas_not_requested — договор ещё не на визах; visas_declined — EDS не принял договор на визы (причина в remark); visas_pending — не все визы поставлены; visas_returned — "
            "виза возвращена с замечанием; no_visa_holder — в компании нет держателя нужного права; "
            "CONTRACT_DEVIATION_PENDING — отступление от шаблона ждёт решения; CONTRACT_NEEDS_OUR_SIGNATURE — нужна "
            "наша подпись до отправки (ДОК-10)"
        ),
    )
    message = serializers.CharField(help_text="Причина словами для сотрудника («Нужны визы: бухгалтер, юрист»)")
    missing = serializers.ListField(
        child=serializers.CharField(), help_text="Роли, чьих виз не хватает, словами в нижнем регистре"
    )
    missing_permissions = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        help_text="Те же визы кодами прав маршрута (`approvals.visa_finance`): Платформа переводит их на язык сотрудника",
    )
    remark = serializers.CharField(
        allow_blank=True, help_text="Замечание визирующего или причина отказа EDS, как написаны; пусто — нет"
    )
    settings_link = serializers.BooleanField(
        help_text="Нужной роли нет ни у одного сотрудника: назначить её можно в настройках (ссылка без тупика)"
    )
    who_can = RefusalPersonSerializer(
        many=True,
        required=False,
        help_text="WAY-1b: кто может назначить роль (правило выдачи CRM, без суперпользователей); только при `no_visa_holder`",
    )


class ContractConflictSerializer(serializers.Serializer):
    """Тело 409 действий по договору и акту: код; при `CONTRACT_VISAS_REQUIRED` (Х-1) ещё причина словами и роли без визы."""

    detail = serializers.CharField(help_text="Код отказа")
    reason = serializers.CharField(required=False, help_text="Причина словами («Нужны визы: бухгалтер, юрист»)")
    missing = serializers.ListField(
        child=serializers.CharField(), required=False, help_text="Роли без визы словами в нижнем регистре"
    )


class RemarkSegmentSerializer(serializers.Serializer):
    op = serializers.ChoiceField(choices=["equal", "del", "ins"])
    text = serializers.CharField(allow_blank=True)


class RemarkItemSerializer(serializers.Serializer):
    point = serializers.CharField(allow_blank=True, help_text="Номер пункта; пусто — у абзаца номера нет")
    kind = serializers.ChoiceField(choices=["changed", "added", "removed"])
    ours = serializers.CharField(allow_blank=True)
    theirs = serializers.CharField(allow_blank=True)
    segments = RemarkSegmentSerializer(many=True)


class RemarkSummarySerializer(serializers.Serializer):
    changed = serializers.ListField(child=serializers.CharField())
    added = serializers.ListField(child=serializers.CharField())
    removed = serializers.ListField(child=serializers.CharField())
    total = serializers.IntegerField()
    more = serializers.IntegerField(
        required=False, help_text="Сколько пунктов не поместилось в списки выше (предел 30 на вид)"
    )
    comparable = serializers.BooleanField(
        help_text="Редакция контрагента сравнена с нашей (DOCX); XLSX и без файла — нет"
    )


class RemarkVoteCardSerializer(serializers.Serializer):
    user = PersonSerializer()
    agree = serializers.BooleanField()
    comment = serializers.CharField(allow_blank=True)
    at = serializers.DateTimeField()


class RemarkCardSerializer(serializers.Serializer):
    """ДП-1: замечания контрагента на согласовании: комментарий, файл, что изменилось, ответы и что можно этому сотруднику."""

    id = serializers.IntegerField()
    edition = serializers.IntegerField()
    received_at = serializers.DateTimeField()
    author_name = serializers.CharField(allow_blank=True)
    comment = serializers.CharField()
    file_name = serializers.CharField(allow_blank=True)
    has_file = serializers.BooleanField()
    summary = RemarkSummarySerializer()
    items = RemarkItemSerializer(many=True)
    votes = RemarkVoteCardSerializer(many=True)
    awaiting = PersonSerializer(many=True, help_text="Кто ещё не ответил")
    deciders = PersonSerializer(many=True, help_text="При разногласии решает: держатели права подписи")
    dispute = serializers.BooleanField(help_text="Есть ответ «Не согласен» и все ответили: решение за директором")
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["vote", "decide"]), help_text="Что можно этому сотруднику сейчас"
    )
    on_behalf = OnBehalfSourceSerializer(
        allow_null=True,
        required=False,
        help_text="КЛИЕНТ-ЗАМЕЧАНИЯ: замечания записал сотрудник «со слов» клиента; `null` — из Кабинета",
    )


class PaperOriginalCardSerializer(serializers.Serializer):
    """OBL-1: внесённый подписанный оригинал — кто подписал от нас и кто внёс."""

    signer_name = serializers.CharField()
    signer_position = serializers.CharField(allow_blank=True)
    signer_without_account = serializers.BooleanField(help_text="Подписал вне системы: учётной записи нет")
    signed_on = serializers.DateField(allow_null=True)
    recorded_by = serializers.CharField(allow_blank=True)
    recorded_at = serializers.DateTimeField(allow_null=True)
    visas_skipped = serializers.BooleanField(help_text="Визы не собирались — оригинал внесён")


class ContractExtraTermsSerializer(serializers.Serializer):
    """CONTRACT-TERMS-1: дополнительные условия редакции: у договора без шаблона — с кнопками, по шаблону — только факты."""

    deviation = serializers.ChoiceField(choices=["none", "requested", "approved", "rejected"])
    text = serializers.CharField(allow_blank=True, help_text="Последний запрошенный текст")
    current = serializers.CharField(
        allow_blank=True, help_text="Действующие условия договора: с них начинается новый запрос"
    )
    approved = serializers.BooleanField(help_text="Действующий текст одобрен держателем «Право»")
    printed = serializers.BooleanField(help_text="В тексте договора есть место для этих условий")
    allowed = serializers.BooleanField(help_text="Настройка компании разрешает дополнительные условия")
    needed = serializers.BooleanField(help_text="Редакция клиента принята, а условия с тех пор не запрашивали")
    deciders = PersonSerializer(many=True, help_text="Кто решает, пока запрос ждёт решения")
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["request_deviation", "decide_deviation"]),
        help_text="Только у договора без шаблона; по шаблону — `template.actions`",
    )


class ContractCardSerializer(ContractRefSerializer):
    can_request_signing = serializers.BooleanField(required=False, help_text=CAN_REQUEST_SIGNING_HELP)
    signing_refusal = serializers.CharField(required=False, allow_blank=True, help_text=SIGNING_REFUSAL_HELP)
    template = ContractTemplateCardSerializer(allow_null=True)
    extra_terms = ContractExtraTermsSerializer(allow_null=True, required=False)
    returned = serializers.BooleanField(
        required=False, help_text="Проект вернули в работу после отправки клиенту; новой редакции он ещё не получал"
    )
    term = ContractTermCardSerializer(allow_null=True, required=False, help_text="Срок: только у подписанного договора")
    total = ProjectMoneySerializer(allow_null=True)
    created_at = serializers.DateTimeField()
    client_agreed_at = serializers.DateTimeField(allow_null=True)
    signed_at = serializers.DateTimeField(allow_null=True)
    has_pdf = serializers.BooleanField()
    has_scan = serializers.BooleanField()
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=CONTRACT_ACTIONS),
        help_text="Что можно сделать СЕЙЧАС этому сотруднику: допустимо из статуса и разрешено правами роли",
    )
    signing_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=CONTRACT_SIGNING_ACTIONS),
        required=False,
        help_text="ДП-1: `mark_signed` — «Отметить: подписан» заметкой, пока договор ожидает подписания и право `contract.sign` есть",
    )
    cancel_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["withdraw"]),
        required=False,
        help_text="DOC-CANCEL: `withdraw` — «Отменить договор», пока он не подписан обеими сторонами и есть право `contract.manage`",
    )
    send_blocker = ContractSendBlockerSerializer(
        allow_null=True,
        required=False,
        help_text="Х-1: пока проект не ушёл клиенту — что мешает его отправить; `null` — ничего (действие `send_to_client` в `actions`)",
    )
    signing_signer = serializers.CharField(
        allow_blank=True,
        required=False,
        help_text="ДОГОВОР-ПОДПИСЬ: кто подписал от компании (имя из EDS) при `signing_state=signed`; иначе пусто",
    )
    signing_signed_at = serializers.DateTimeField(
        allow_null=True,
        required=False,
        help_text="ДОГОВОР-ПОДПИСЬ: когда подписала наша сторона (при `signing_state=signed`, любой порядок с согласованием клиента); иначе `null`",
    )
    remark = RemarkCardSerializer(
        allow_null=True, required=False, help_text="ДП-1: замечания контрагента на согласовании; `null` — их нет"
    )
    agreed_remark = RemarkCardSerializer(
        allow_null=True,
        required=False,
        help_text="SIGN-ORDER-2: принятая редакция клиента, по которой готовится новая; отвечать по ней нечего",
    )
    record_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["record_remark"]),
        required=False,
        help_text="КЛИЕНТ-ЗАМЕЧАНИЯ: `record_remark` — «Записать замечания клиента», пока договор у клиента и есть право `contract.manage`",
    )
    original_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["record_original"]),
        required=False,
        help_text="OBL-1: `record_original` — «Внести подписанный оригинал», пока договор не подписан и есть право `contract.sign`",
    )
    paper_original = PaperOriginalCardSerializer(
        allow_null=True,
        required=False,
        help_text="OBL-1: что внесено на бумаге (подписант, дата, кто внёс, «визы не собирались»); `null` — оригинал не вносили",
    )
    can_resend = serializers.BooleanField(
        required=False, help_text="Договор на согласовании у клиента: этому сотруднику можно отправить его повторно"
    )
    not_delivered = serializers.BooleanField(
        required=False, help_text="Последнее сообщение о документе кому-то из получателей не дошло (OUT-D)"
    )
    client_reachable = serializers.BooleanField(
        allow_null=True,
        required=False,
        help_text=(
            "БЕЗ-КАНАЛА-1: договор отправлен клиенту — есть ли у него адрес, куда дошло письмо с личной ссылкой в Кабинет; "
            "`false` — клиенту ничего не ушло, договор нужно передать иначе; `null` — договор клиенту не отправлялся"
        ),
    )
    history = ProjectJournalEntrySerializer(many=True)
    client_links = DocumentClientLinksSerializer(
        allow_null=True,
        required=False,
        help_text="Получатели ссылок на документ (как `…/client-links/`); `null` — этому сотруднику отправлять его нельзя",
    )


LETTER_MAIL_HELP = "SEND-TRUE-2: письмо с документом — поставлено, принято или не дошло; null — итог неизвестен"


class InvoiceCardSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=INVOICE_WORDS)
    total = ProjectMoneySerializer(allow_null=True)
    paid = ProjectMoneySerializer(allow_null=True)
    balance_due = ProjectMoneySerializer(allow_null=True)
    issued_at = serializers.DateField(allow_null=True)
    due_date = serializers.DateField(allow_null=True)
    has_pdf = serializers.BooleanField()
    sent_to_client = serializers.BooleanField(help_text="Счёт передан клиенту через окно «Отправка»")
    not_delivered = serializers.BooleanField(
        required=False, help_text="Последнее сообщение о документе кому-то из получателей не дошло (OUT-D)"
    )
    sent_to_client_on = serializers.DateField(
        allow_null=True, help_text="Когда; `null` — не передан или точная дата не записана"
    )
    mail = LetterMailSerializer(allow_null=True, required=False, help_text=LETTER_MAIL_HELP)
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["cancel"]),
        required=False,
        help_text="DOC-CANCEL: `cancel` — «Отменить счёт», пока по нему нет оплат и есть право `finance.invoice`",
    )
    can_send = serializers.BooleanField(
        help_text="Выставленный счёт этот сотрудник может отправить клиенту (право `finance.invoice`)"
    )
    can_request_signing = serializers.BooleanField(required=False, help_text=CAN_REQUEST_SIGNING_HELP)
    signing_refusal = serializers.CharField(required=False, allow_blank=True, help_text=SIGNING_REFUSAL_HELP)
    client_links = DocumentClientLinksSerializer(
        allow_null=True,
        required=False,
        help_text="Получатели ссылок на документ (как `…/client-links/`); `null` — этому сотруднику отправлять его нельзя",
    )


class ActCardSerializer(ActRefSerializer):
    can_request_signing = serializers.BooleanField(required=False, help_text=CAN_REQUEST_SIGNING_HELP)
    signing_refusal = serializers.CharField(required=False, allow_blank=True, help_text=SIGNING_REFUSAL_HELP)
    total = ProjectMoneySerializer(allow_null=True)
    issued_at = serializers.DateField(allow_null=True)
    signed_at = serializers.DateTimeField(allow_null=True)
    rejection_reason = serializers.CharField(allow_blank=True)
    has_pdf = serializers.BooleanField()
    sent_to_client = serializers.BooleanField(help_text="Акт передан клиенту через окно «Отправка»")
    sent_to_client_on = serializers.DateField(allow_null=True, help_text="Когда передан первый раз; не передан — null")
    not_delivered = serializers.BooleanField(
        required=False, help_text="Последнее сообщение о документе кому-то из получателей не дошло (OUT-D)"
    )
    mail = LetterMailSerializer(allow_null=True, required=False, help_text=LETTER_MAIL_HELP)
    can_send = serializers.BooleanField(help_text="Выпущенный акт можно отправить клиенту этому сотруднику")
    actions = serializers.ListField(child=serializers.ChoiceField(choices=ACT_ACTIONS))
    cancel_actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["cancel"]),
        required=False,
        help_text="DOC-CANCEL: `cancel` — «Аннулировать акт» (проект или выпущен; причина обязательна)",
    )
    history = ProjectJournalEntrySerializer(many=True)
    client_links = DocumentClientLinksSerializer(
        allow_null=True,
        required=False,
        help_text="Получатели ссылок на документ (как `…/client-links/`); `null` — этому сотруднику отправлять его нельзя",
    )


class FulfillmentCardSerializer(serializers.Serializer):
    status = serializers.CharField(allow_null=True)
    status_name = serializers.CharField(allow_null=True)
    expected_delivery_date = serializers.DateField(allow_null=True)
    shipped_at = serializers.DateTimeField(allow_null=True)
    delivered_at = serializers.DateTimeField(allow_null=True)
    accepted_at = serializers.DateTimeField(allow_null=True)
    tracking_number = serializers.CharField(allow_blank=True, help_text="№ накладной перевозчика или трек")
    carrier = serializers.CharField(allow_blank=True)
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["in_transit", "delivered"]),
        help_text="Отметки доставки, доступные этому сотруднику сейчас (статус исполнения и право `fulfillment.manage`)",
    )
    goods_not_shipped = serializers.BooleanField(
        help_text="Товар с карточкой каталога ещё не отгружен со склада: отметки доставки не предлагаются (`actions` пуст)"
    )
    proof_attachment_id = serializers.IntegerField(
        allow_null=True, help_text="Вложение подтверждения доставки (`/sourcing/attachments/{id}/download/`)"
    )
    proof_name = serializers.CharField(allow_null=True, help_text="Имя файла подтверждения доставки")


class DeliveryMarkInSerializer(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=["in_transit", "delivered"], help_text="`in_transit` — отправлено, в пути; `delivered` — доставлено"
    )
    on_date = serializers.DateField(help_text="Дата отправки или доставки; не позже сегодня и не раньше отправки")
    waybill = serializers.CharField(
        required=False, allow_blank=True, max_length=128, help_text="№ накладной перевозчика"
    )
    file = serializers.FileField(required=False, help_text="Подтверждение доставки: накладная, фото, PDF (до 20 МБ)")
    channel = serializers.ChoiceField(
        choices=["phone", "email", "messenger", "in_person", "paper"],
        required=False,
        help_text="Как стало известно об отправке или доставке: телефон, почта, мессенджер, лично, бумага (по желанию)",
    )


class DeliveryLineRecordSerializer(serializers.Serializer):
    """Кто записал решение клиента по строке и откуда оно; итог претензии (КЛИЕНТ-ЗА-2)."""

    kind = serializers.CharField(allow_blank=True)
    recorded_by_name = serializers.CharField(allow_blank=True)
    channel = serializers.CharField(allow_blank=True)
    counterparty_person = serializers.CharField(allow_blank=True)
    occurred_on = serializers.DateField(allow_null=True)
    evidence_name = serializers.CharField(allow_blank=True)
    claim = serializers.CharField(allow_blank=True)
    claimed_at = serializers.DateTimeField(
        allow_null=True,
        help_text="CLAIM-LATE-2: когда подана претензия (по журналу); `null` — претензии нет или записи нет",
    )
    resolution = serializers.CharField(allow_blank=True)
    resolution_note = serializers.CharField(allow_blank=True)
    settled_by_name = serializers.CharField(allow_blank=True)


class DeliveryLineCardSerializer(serializers.Serializer):
    line_no = serializers.IntegerField()
    title = serializers.CharField(allow_blank=True)
    quantity = QuantityField(allow_null=True)
    shipped_quantity = serializers.DecimalField(
        max_digits=14,
        decimal_places=3,
        allow_null=True,
        help_text="SHIP-NEXT-1: отгружено со склада по этой строке; `null` — отгрузок не было или строка не складская",
    )
    unit = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    eta = serializers.DateField(allow_null=True)
    shipped_at = serializers.DateTimeField(allow_null=True)
    tracking = serializers.CharField(allow_blank=True)
    actions = serializers.ListField(
        child=serializers.CharField(),
        help_text="Что сотрудник может записать за клиента по строке сейчас: `accept`, `claim`, `settle`",
    )
    client_record = DeliveryLineRecordSerializer(allow_null=True)


class ProjectAwaitingSerializer(serializers.Serializer):
    waits_for = serializers.ChoiceField(
        choices=[
            "request_signing",
            "visas",
            "sign",
            "sign_ours",
            "deviation",
            "send_to_client",
            "client",
            "mark_signed",
        ],
        help_text="Чего ждёт сделка по договору: отправить на визы, визы, подпись уполномоченного, наша подпись до отправки, решение по отступлению, отправить клиенту, согласие клиента, отметка подписи",
    )
    who = PersonSerializer(
        many=True,
        help_text="Кто может сделать шаг (по праву роли); пусто у шагов без имён: визы, подпись уполномоченного, клиент",
    )


class ProjectWhoCanSerializer(serializers.Serializer):
    request_signing = PersonSerializer(many=True, help_text="Кто отправляет договор на визы (право `contract.manage`)")
    mark_signed = PersonSerializer(many=True, help_text="Кто отмечает договор подписанным (право `contract.sign`)")
    issue_act = PersonSerializer(many=True, help_text="Кто выпускает акт (право `fulfillment.act`)")
    create_invoice = PersonSerializer(
        many=True, help_text="WAY-1b: кто выставляет счёт вручную (право `finance.invoice`)"
    )
    mark_delivery = PersonSerializer(
        many=True, help_text="SUPPLY-STUCK: кто ставит отметки «В пути» и «Доставлено» (право `fulfillment.manage`)"
    )
    supply = PersonSerializer(
        many=True, help_text="SUPPLY-STUCK: кто заказывает недостающее партнёру (право `supply.manage`)"
    )


class CancelledDocumentSerializer(serializers.Serializer):
    """DOC-CANCEL: отменённый счёт или акт проекта — строка «зачёркнуто, Отменён»: документ был, его отменили."""

    id = serializers.IntegerField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=["cancelled"])
    total = ProjectMoneySerializer(allow_null=True)
    cancelled_at = serializers.DateTimeField(allow_null=True)
    reason = serializers.CharField(
        allow_blank=True, help_text="Причина отмены из журнала проекта; у старых записей пусто"
    )


class MissingItemSerializer(serializers.Serializer):
    """SUPPLY-STUCK: позиция, которую не закрывают ни склад, ни резерв, ни заказ партнёру."""

    item_id = serializers.IntegerField(help_text="Строка КП")
    title = serializers.CharField()
    quantity = QuantityField(help_text="Сколько не закрыто")
    unit = serializers.CharField(allow_blank=True)
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=["order"]),
        help_text="Что может сделать этот сотрудник: `order` — заказать у партнёра (право `supply.manage`)",
    )


class ProjectCardSerializer(ProjectRowSerializer):
    awaiting = ProjectAwaitingSerializer(
        allow_null=True,
        help_text="КОНТРАКТ-РОЛИ: чего ждёт сделка по договору и от кого; `null` — договор подписан или не создан",
    )
    who_can = ProjectWhoCanSerializer(help_text="КОНТРАКТ-РОЛИ: кто может действие, недоступное этому сотруднику")
    quote = QuoteCardSerializer(allow_null=True)
    contract = ContractCardSerializer(allow_null=True)
    client_receives = ProjectClientReceivesSerializer(
        help_text="OUT-A2: что клиент получит после действия — «Клиент получит: …» до нажатия, решением сервера"
    )
    can_create_contract = serializers.BooleanField(
        help_text="КП принято, договора нет, и у сотрудника есть право `contract.manage`: можно сформировать проект"
    )
    invoices = InvoiceCardSerializer(many=True)
    cancelled_invoices = CancelledDocumentSerializer(
        many=True, required=False, help_text="DOC-CANCEL: отменённые счета проекта (в `invoices` их нет)"
    )
    cancelled_acts = CancelledDocumentSerializer(
        many=True, required=False, help_text="DOC-CANCEL: аннулированные акты проекта (в `act` их нет)"
    )
    can_create_invoice = serializers.BooleanField(
        required=False,
        help_text="DOC-CANCEL: у сотрудника есть право `finance.invoice` и проект не выполнен — можно выставить счёт вручную",
    )
    act = ActCardSerializer(allow_null=True)
    fulfillment = FulfillmentCardSerializer(allow_null=True)
    can_mark_delivery = serializers.BooleanField(
        help_text="SUPPLY-STUCK: у сотрудника есть право `fulfillment.manage`: он ставит отметки доставки"
    )
    missing_items = MissingItemSerializer(
        many=True,
        help_text="SUPPLY-STUCK: позиции без склада, резерва и заказа партнёру — по ним проект не дойдёт до «Отгружено»",
    )
    delivery_wait = serializers.ChoiceField(
        choices=["invoice", "reserve", "order", "send_order", "confirm", "receipt", "shipment", "mark"],
        allow_null=True,
        help_text="WAY-3: следующий шаг поставки: `invoice` — выставить счёт, `reserve` — зарезервировать товар со склада, "
        "`order` — заказать недостающее, `send_order` — отправить черновик заказа, `confirm` — дождаться подтверждения "
        "поставщика, `receipt` — принять товар, `shipment` — отгрузить, `mark` — отметить доставку; `null` — уже отмечено "
        "или закрыто",
    )
    delivery_can_act = serializers.BooleanField(help_text="Может ли этот сотрудник сделать шаг `delivery_wait`")
    delivery_needs_contract = serializers.BooleanField(
        help_text="Шаг отгрузки или отметки ждёт подписанного договора: действия нет, кто подписывает — `who_can.mark_signed`"
    )
    delivery_mark = serializers.ChoiceField(
        choices=["in_transit", "delivered"],
        allow_null=True,
        help_text="SHIP-NEXT-1: какую отметку ждёт уже отгруженный проект (`delivery_wait` = `mark`); `null` — не отгружен "
        "или уже доставлен. `who_can.mark_delivery` при этом называет того, кто отгрузил (если он вправе отметить)",
    )
    delivery_order = serializers.CharField(
        allow_null=True, help_text="Номер заказа партнёру шага `send_order`, `confirm` или `receipt`"
    )
    delivery_closing = serializers.ChoiceField(
        choices=["acceptance", "claim"],
        allow_null=True,
        required=False,
        help_text="SHIP-NEXT-2: что остаётся после доставки — приёмка клиентом (`acceptance`) или претензия по строке "
        "(`claim`); `null` — ждать нечего (не доставлено, уже принято или проект выполнен)",
    )
    delivery_lines = DeliveryLineCardSerializer(many=True)
    shipment_trackings = serializers.ListField(
        child=serializers.CharField(),
        help_text="SHIP-NEXT-1: трек-номера всех складских отгрузок проекта по порядку, без повторов",
    )
    journal = ProjectJournalEntrySerializer(many=True)
    do_not_work = DoNotWorkFacts(
        allow_null=True,
        help_text="Х-8: у компании проекта отметка «Не работать» — полоса в карточке; документы в работе не отменяются",
    )


class ContractTransitionInSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, help_text="Обязательна для `reject`")
    note = serializers.CharField(required=False, allow_blank=True, help_text="Заметка в журнал (оператор ЭДО, ссылка)")
    # A2 волны 18a: согласие клиента записывает сотрудник — как клиент сообщил и кто со стороны клиента.
    channel = serializers.ChoiceField(
        choices=["phone", "email", "messenger", "in_person", "paper"],
        required=False,
        help_text="Обязателен для `client-agreed`: как клиент сообщил согласие",
    )
    counterparty_person = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=200,
        help_text="Обязателен для `client-agreed`: кто со стороны клиента",
    )
    send_token = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text=(
            "Обязателен для `send-to-client`: подпись окна «Отправка» (`GET send-window/`). Без неё — 409 "
            "`SEND_CONFIRMATION_REQUIRED`, с устаревшей (получатели или каналы изменились) — 409 `SEND_WINDOW_STALE`."
        ),
    )


class ContractRemarkVoteInSerializer(serializers.Serializer):
    agree = serializers.BooleanField(help_text="`true` — «Согласен», `false` — «Не согласен»")
    comment = serializers.CharField(required=False, allow_blank=True, help_text="Обязателен при «Не согласен»")


class ContractRemarkDecideInSerializer(serializers.Serializer):
    accept = serializers.BooleanField(help_text="`true` — принять редакцию контрагента, `false` — ответить своей")
    text = serializers.CharField(
        required=False, allow_blank=True, help_text="Ответ контрагенту; обязателен при `accept=false`"
    )


@extend_schema_field(
    {
        "type": "string",
        "maxLength": 200,
        "x-free-text": "у клиента без Кабинета нет записи контакта: кто сообщил, вписывает сотрудник",
    }
)
class _ToldByField(serializers.CharField):
    """Кто у клиента сообщил (КЛИЕНТ-ЗАМЕЧАНИЯ): текст, записи контакта нет."""


class ClientOnBehalfInSerializer(serializers.Serializer):
    """КЛИЕНТ-ЗАМЕЧАНИЯ: откуда запись «со слов клиента»: как сообщил, кто у клиента, когда (не позже сегодня)."""

    channel = serializers.ChoiceField(
        choices=["phone", "email", "messenger", "in_person", "paper"], help_text="Как клиент сообщил"
    )
    counterparty_person = _ToldByField(max_length=200, help_text="Кто со стороны клиента")
    occurred_on = serializers.DateField(help_text="Когда клиент сообщил; не позже сегодня")


class ContractRecordRemarkInSerializer(ClientOnBehalfInSerializer):
    comment = serializers.CharField(max_length=4000, help_text="Замечания клиента словами")
    file = serializers.FileField(
        required=False, help_text="Своя редакция клиента (DOCX или XLSX); идёт на согласование ответственных"
    )


class ContractScanInSerializer(serializers.Serializer):
    file = serializers.FileField(help_text="Скан подписанного договора: PDF, jpg, png или webp до 20 МБ")
    note = serializers.CharField(required=False, allow_blank=True)


class ContractSignerInSerializer(serializers.Serializer):
    """Подписант от нашей стороны — из реестра полномочий EDS: сотрудник с учётной записью или человек без неё (ровно один)."""

    signer_crm_user_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    signer_person_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)


class ContractOriginalInSerializer(ContractSignerInSerializer):
    file = serializers.FileField(
        help_text="Скан подписанного на бумаге договора (обе подписи): PDF, jpg, png или webp до 20 МБ"
    )
    signed_on = serializers.DateField(help_text="Когда подписан оригинал; не позже сегодня")


class ContractPaperSignerSerializer(serializers.Serializer):
    """Кто вправе подписать договор от нас (ответ EDS): имя и должность — как в реестре и справочнике людей."""

    crm_user_id = serializers.IntegerField(allow_null=True)
    erp_person_id = serializers.IntegerField(allow_null=True)
    full_name = serializers.CharField()
    position = serializers.CharField(allow_null=True)
    signs_off_system = serializers.BooleanField(help_text="Нет учётной записи: подписывает вне системы")
    basis_text = serializers.CharField(allow_null=True)
    by_default = serializers.BooleanField(
        required=False, help_text="false — можно назвать, но без выбора не берётся (замещён, задача у заместителя)"
    )
    replaced = serializers.JSONField(required=False, allow_null=True, help_text="Замещён: `{by, until}`")
    signature_bar = serializers.JSONField(
        required=False, allow_null=True, help_text="Подписать этот договор не может: ставил визу за замещаемого"
    )


class ContractPaperSignersSerializer(serializers.Serializer):
    signers = ContractPaperSignerSerializer(many=True)


class ActScanInSerializer(serializers.Serializer):
    file = serializers.FileField(help_text="Скан подписанного акта: PDF, jpg, png или webp до 20 МБ")


class ActAcceptedInSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(
        choices=["phone", "email", "messenger", "in_person", "paper"], help_text="Как клиент сообщил о приёмке"
    )
    counterparty_person = serializers.CharField(max_length=200, help_text="Кто со стороны клиента")
    occurred_on = serializers.DateField(required=False, help_text="Когда; пусто — сегодня, не в будущем")
    note = serializers.CharField(required=False, allow_blank=True, max_length=2000, help_text="Заметка (или скан)")
    file = serializers.FileField(required=False, help_text="Скан подписанного акта (или заметка): PDF, jpg, png, webp")


class DeliveryClientRecordInSerializer(serializers.Serializer):
    action = serializers.CharField(
        help_text="`accept` — клиент принял (вся поставка или строки), `claim` — претензия по строке, `settle` — закрыть претензию",
    )
    line_nos = serializers.CharField(
        required=False, allow_blank=True, help_text="Номера строк через запятую; пусто — вся поставка (для `accept`)"
    )
    channel = serializers.ChoiceField(
        choices=["phone", "email", "messenger", "in_person", "paper"], required=False, help_text="Как клиент сообщил"
    )
    counterparty_person = serializers.CharField(required=False, max_length=200, help_text="Кто со стороны клиента")
    occurred_on = serializers.DateField(required=False, help_text="Когда; пусто — сегодня")
    note = serializers.CharField(
        required=False, allow_blank=True, max_length=2000, help_text="Текст претензии или итога"
    )
    outcome = serializers.ChoiceField(
        choices=["accepted", "replaced", "returned", "price_reduced"],
        required=False,
        help_text="Итог претензии (`settle`)",
    )
    file = serializers.FileField(required=False, help_text="Подтверждение клиента: письмо, фото, PDF (до 20 МБ)")


class ActReturnInSerializer(serializers.Serializer):
    reason = serializers.CharField(help_text="Причина возврата акта заказчиком — обязательна")


class ContractFlowSerializer(ContractSerializer):
    """Ответ действий по договору (D2-5): тот же договор, но имена подписантов честно могут быть пустыми — подпись
    вне платформы, подписантов ERP может не знать. Отдельный компонент: у прежних операций схема не меняется."""

    client_signer_name = serializers.CharField(
        source="client_signer.get_full_name", read_only=True, default=None, allow_null=True
    )
    manager_signer_name = serializers.CharField(
        source="manager_signer.get_full_name", read_only=True, default=None, allow_null=True
    )


class ActFlowSerializer(ActSerializer):
    """Ответ действий по акту (D2-5): подписанты акта могут быть неизвестны (скан, возврат)."""

    issuer_signer_name = serializers.CharField(
        source="issuer_signer.get_full_name", read_only=True, default=None, allow_null=True
    )
    acceptor_signer_name = serializers.CharField(
        source="acceptor_signer.get_full_name", read_only=True, default=None, allow_null=True
    )


class OutboxRecipientSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="Имя получателя (нет — адрес).")
    address = serializers.CharField(allow_blank=True, help_text="Адрес письма; пусто — только Кабинет или бот.")
    channels = serializers.ListField(child=serializers.CharField(), help_text="`email`, `telegram`, `cabinet`.")
    document_letter = serializers.BooleanField(
        help_text="Этому человеку уходит письмо с документом (с подписью сотрудника), а не уведомление Кабинета."
    )


class OutboxUnreachableSerializer(serializers.Serializer):
    name = serializers.CharField()
    address = serializers.CharField(allow_blank=True)
    sees_in_portal = serializers.BooleanField(
        required=False, help_text="Увидит, только если сам войдёт в Кабинет; получателем не считается"
    )


class OutboxWindowSerializer(serializers.Serializer):
    """Окно «Отправка» для счёта, договора или акта (OUTBOX): что, кому, как, от кого, на каком языке."""

    kind = serializers.ChoiceField(choices=["invoice", "contract"])
    number = serializers.CharField(allow_blank=True)
    title = serializers.CharField(help_text="Тема письма — ровно та, что увидит получатель.")
    recipients = OutboxRecipientSerializer(many=True)
    channels = serializers.ListField(child=serializers.CharField())
    unreachable = OutboxUnreachableSerializer(
        many=True,
        help_text="Кого ничем не достать: нет почты, Telegram и доступа в Кабинет; получателями не считаются.",
    )
    last_sent_on = serializers.DateField(
        allow_null=True, help_text="Когда отправляли в последний раз (акт); иначе null."
    )
    reaches_nobody = serializers.BooleanField(help_text="Получателей нет: отправлять некому.")
    company_id = serializers.IntegerField(
        allow_null=True, help_text="Компания-контрагент документа: в её карточке добавляют получателя."
    )
    request_number = serializers.CharField(
        required=False, allow_null=True, help_text="Номер заявки сделки: в окне меняют её контакт."
    )
    from_name = serializers.CharField(allow_blank=True, help_text="Исполнитель сделки; пусто — подпишет компания.")
    signature_executor_id = serializers.IntegerField(
        allow_null=True, help_text="CRM id того, кто подпишет письмо; null — подпишет компания (SIG-3)."
    )
    reply_to = serializers.ListField(child=serializers.CharField(), help_text="Почта исполнителя сделки (если есть).")
    reply_to_company_mailbox = serializers.BooleanField(help_text="Ответы получает ещё и входящий ящик компании.")
    language = serializers.CharField(help_text="Язык письма: `ru`, `uz`, `en`.")
    attachment_pdf = serializers.BooleanField()
    token = serializers.CharField(help_text="Подпись показанного: возвращается в запросе отправки.")


class ActOutboxWindowSerializer(OutboxWindowSerializer):
    """То же окно для акта. Отдельная схема: новое значение в `kind` прежних окон сломало бы их потребителей."""

    kind = serializers.ChoiceField(choices=["act"])


class OutboxSendInSerializer(serializers.Serializer):
    send_token = serializers.CharField(help_text="`token` окна «Отправка», которое видел человек.")


class OutboxSendInOptionalSerializer(serializers.Serializer):
    send_token = serializers.CharField(
        required=False, help_text="`token` окна «Отправка»: выставить и отправить одним действием."
    )
