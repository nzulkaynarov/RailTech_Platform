"""DTO лидов, переписки, входящих и действий (SPEC §10.1)."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.mail_delivery import Reason as MailReason
from app.domain.mail_delivery import State as MailState
from app.schemas.close_reasons import CloseReasonOption, LocalizedName
from app.schemas.inbound_mail import InboundMailReplyBody
from app.schemas.notices import EmailUndeliverableOut, InvitationOut, NoticeOut


class EscalationOut(BaseModel):
    id: int
    priority: str
    status: str
    reason_codes: list[str]
    reason_text: str | None
    recommendation: str | None
    taken_by_user_id: int | None
    taken_at: datetime | None
    sla_due_at: datetime | None
    snoozed_until: datetime | None
    created_at: datetime
    # «Передать менеджеру» первой линией (D17G-1): кто передал и тип обращения; бот — `None`.
    handed_by_user_id: int | None = None
    handed_by_user_name: str | None = None
    request_type: str | None = None


class HandoffFacts(BaseModel):
    """Факты квалификации от бота (коды CRM: срок `<1m|<3m|<12m|>12m`, роль `decision_maker|…`)."""

    interest: list[str] = Field(default_factory=list)  # названия продуктов из справочника
    timeline: str | None = None
    decision_role: str | None = None
    budget_hint: str | None = None
    company: str | None = None
    company_size: str | None = None
    region: str | None = None


class HandoffNote(BaseModel):
    """Записка передачи (CRM-06, D1-1): запрос, факты, причина, рекомендуемый шаг — как в
    карточке канала команды, без сырых кодов продуктов. Причины — коды `reason_codes`
    (подписи — у экрана)."""

    request: str | None = None
    facts: HandoffFacts = Field(default_factory=HandoffFacts)
    reason_codes: list[str] = Field(default_factory=list)
    reason_text: str | None = None
    recommendation: str | None = None
    # Последнее сообщение лида, до 200 символов (как в карточке канала).
    last_lead_message: str | None = None


class LeadOut(BaseModel):
    id: int
    display_name: str
    language: str
    stage: str
    score: int
    owner_mode: str
    assigned_user_id: int | None
    assigned_user_name: str | None = None
    client_id: int | None = None
    # ТЕСТ-2: лид тестовой компании; `true` только при `?test=all`, без него таких лидов нет.
    # Причина отказа, которую выбрал закрывший лид (отказом, не спамом/тестом/дублем); берётся из
    # сделки лида. `lost_reason` — текст записи (подпись-снимок или прежний текст),
    # `lost_reason_code` — код значения справочника ERP, `lost_reason_names` — его подписи на трёх
    # языках (нет кода или справочник недоступен — пусто: показывается текст как есть).
    lost_reason: str | None = None
    lost_reason_code: str | None = None
    lost_reason_names: LocalizedName | None = None
    is_test: bool = False
    # «Спам» | «тест» | «дубль» (LH-1): отброшенный лид в «Закрытых» — итог не «Отказ».
    discarded_kind: Literal["spam", "test", "duplicate"] | None = None
    # Лид написал после последнего ответа менеджера (аудит P-23).
    unread: bool = False
    need_summary: str | None
    product_interest: list[str]
    last_lead_msg_at: datetime | None
    # LEADS-WAIT-1: since when the client waits for our answer; null - not waiting. The same rule
    # as the «waiting» and «overdue» views of `GET /leads`.
    waiting_since: datetime | None = None
    created_at: datetime
    escalation: EscalationOut | None = None
    # Откуда пришёл лид (M3-CRM-05): telegram | web | phone | email | referral (| sandbox).
    source: str = "telegram"
    # Статус лида для Платформы (CRM-02, W16-D1-2): вкладки «Лиды» —
    # docs/architecture/integration-map.md §3.1. CRM заполняет всегда; `null` — терпимый читатель
    # (строковое умолчание у перечисления ломало типы сгенерированных моделей BFF).
    platform_status: (
        Literal["new", "dialog", "wants_quote", "no_answer", "client", "lost", "handed_partner"]
        | None
    ) = None

    # Записка передачи — только в `GET /inbox` (CRM-06); в остальных выдачах null.
    handoff_note: HandoffNote | None = None
    # Канал последнего сообщения клиента — туда уйдёт ответ менеджера (CHAT-1): `telegram` |
    # `cabinet`; null — клиент ещё не писал. Только в `GET /inbox` и карточке лида.
    reply_channel: str | None = None
    # «Люди» (PL-1): компания лида — колонка или, если пуста, ответ бота (`qualification.company`),
    # и есть ли у лида телефон, почта, Telegram. Значений контактов в списке нет — их открывает
    # «Показать контакты» с записью в журнал.
    company_name: str | None = None
    # SEC-CRM-4: лид называет себя контактом этой компании, это не подтверждено (компании нет).
    unconfirmed_company: str | None = None
    has_phone: bool = False
    has_email: bool = False
    has_telegram: bool = False
    # RESP-1: «Взять» в строке — ответ того же правила, что и само действие (`lead_acting`).
    can_take: bool = False
    # «Разобрать» (первая линия) и «Создать заявку» в строке: ответы `decide` на те же действия.
    can_hand_over: bool = False
    can_create_request: bool = False
    # Куда уйдёт ответ менеджера на самом деле (CH-1, `domain/reply_channel.py`): `telegram` |
    # `cabinet` | `email`; null — отвечать некуда, причина в `reply_blocked`: `no_consent` |
    # `no_email_consent` | `email_undeliverable` | `phone_only` | `no_contact`. Только в
    # `GET /inbox` и карточке лида; у остальных выдач null.
    reply_via: Literal["telegram", "cabinet", "email"] | None = None
    reply_blocked: (
        Literal["no_consent", "no_email_consent", "email_undeliverable", "phone_only", "no_contact"]
        | None
    ) = None
    # «Вернуть боту» имеет смысл, только если у лида есть чат Telegram; null — не считали.
    can_return_to_bot: bool | None = None


class LeadLetterOut(BaseModel):
    """The letter the lead was made from: a reference («Открыть письмо»), not a copy of its body."""

    inbound_mail_id: int
    subject: str


class HandedPartnerOut(BaseModel):
    """Who the lead was handed to (LEAD-CLOSE-2): ERP company id, its name at closing, the note."""

    company_id: int
    name: str
    comment: str | None = None


class HandedLeadOut(BaseModel):
    """A lead handed to the partner (history of the company card in the Platform)."""

    lead_id: int
    name: str
    handed_at: datetime
    comment: str | None = None


class HandedLeadList(BaseModel):
    items: list[HandedLeadOut]


class LeadOriginOut(BaseModel):
    """Where the lead came from beyond the channel: form key, landing path, referrer, UTM."""

    form: str | None = None
    page: str | None = None
    referrer: str | None = None
    utm: dict[str, str] | None = None
    landing_language: str | None = None


class PersonRefOut(BaseModel):
    id: int
    name: str


class LeadMyAccess(BaseModel):
    """Что этому сотруднику разрешено с лидом (LEAD-CLOSE-PATH): решает сервер, окно «Закрыть»
    только показывает. `led_by_name` — кто ведёт лида, когда это другой человек и закрыть может
    держатель зоны или администратор (история получит «закрыл … (вёл …)»)."""

    close: bool = False
    discard: bool = False
    take: bool = False
    # «Ответить» без отдельного «Взять» (RESP-1): владелец, заместитель, держатель возможности
    # «распоряжаться чужими лидами» или свободный лид; первый ответ свободному лиду берёт его.
    reply: bool = False
    # «Передать коллеге»: владелец, заместитель, держатель возможности, держатель зоны владельца.
    reassign: bool = False
    create_request: bool = False
    edit: bool = False
    # «Отложить» / «Вернуть из отложенных» и «Вернуть боту»: то же решение, что у самих действий.
    snooze: bool = False
    return_to_bot: bool = False
    # «Передать менеджеру» первой линией: лида не ведёт человек (или ведущий не работает).
    hand_over: bool = False
    # Кто может то, чего нельзя вам (владелец, держатели возможности): имена для подсказки.
    who_can: list[PersonRefOut] = Field(default_factory=list)
    # «Клиент получит»: что уйдёт клиенту по кнопке «Запросить номер» (текст сообщения бота или
    # тема письма); null — по кнопке ничего не уйдёт. «Взять», ответ и «Вернуть боту» сами клиенту
    # ничего не шлют (OUT-TIMER-1).
    request_phone_notice: str | None = None
    led_by_user_id: int | None = None
    led_by_name: str | None = None


class MessengerHolder(BaseModel):
    """The contact who already holds the lead's messenger account."""

    contact_id: int
    contact_name: str
    client_name: str


class LeadDetail(LeadOut):
    # The lead's messenger already belongs to this contact: it cannot be given to another one.
    messenger_holder: MessengerHolder | None = None
    qualification: dict[str, Any]
    consent_given_at: datetime | None
    # Как получено согласие, если его отметил сотрудник: phone | email | paper (D-8); у согласия
    # из бота и формы — null.
    consent_method: str | None = None
    tg_username: str | None
    # Номер из карточки (сайт/звонок/почта) или из кнопки «Поделиться номером» в боте (Q-020),
    # E.164; удаляется по /delete.
    phone_e164: str | None = None
    # Контакты лида без Telegram (M3-CRM-05).
    email: str | None = None
    # Телефон основного контакта клиента, если лид привязан к клиенту (Q-011).
    client_phone_e164: str | None = None
    # Что клиент выбрал в форме для ответа: `email` | `telegram` (КАН-1); null — не выбирал.
    reply_to: Literal["email", "telegram"] | None = None
    # Когда клиента в последний раз просили о номере (КАН-4); null — не просили.
    phone_requested_at: datetime | None = None
    # Контакт клиента лида, в котором сервер узнал самого лида (телефон, почта или Telegram); null —
    # лид для компании новый человек. Основной контакт компании не подставляется.
    client_contact_id: int | None = None
    notes_count: int
    snoozed_until: datetime | None
    # Открытый сервисный запрос лида или его клиента — ссылка из карточки (Q-017).
    open_service_request_id: int | None = None
    # Режим бэк-офиса и привязки к ERP (ADR-0022, M3-CRM-03)
    backoffice_mode: str = "local"
    erp_company_id: int | None = None
    erp_deal_id: int | None = None
    # Клиент лида уже в ERP (есть `erp_company_id`); `False` и у лида без клиента (FIX-34b).
    client_in_erp: bool = False
    # Состояние передачи клиента лида в бэк-офис (FIX-31, `clients.erp_handoff_*`).
    client_handoff_status: Literal["pending", "done", "failed"] | None = None
    client_handoff_error: str | None = None
    # Запрос с сайта (D1-9): срок первого ответа, пока лид без ответственного (иначе null), и
    # просрочен ли он.
    first_response_due_at: datetime | None = None
    first_response_overdue: bool = False
    # Origin facts of a web-form lead (LID-5); null for other channels and older leads.
    origin: "LeadOriginOut | None" = None
    # Лид, на который указывает дубль (LH-1).
    duplicate_of_lead_id: int | None = None
    # Письмо, из которого заведён лид (последнее по лиду): тема и ссылка; тела письма в лиде нет.
    letter: "LeadLetterOut | None" = None
    # Копия ответа по почте (CONV-1): «Кому» и «Копия» последнего письма клиента без наших адресов
    # и самого клиента; пусто — ответ уйдёт не письмом или копии нет. Композитор показывает
    # «Копия: …», адреса можно убрать.
    reply_cc: list[str] = Field(default_factory=list)
    # «Передан как партнёр» (ЛП-1): заявка кандидата в ERP; `discarded_kind` у такого лида пуст.
    partner_application_id: int | None = None
    # «Передан партнёру» (LEAD-CLOSE-2): партнёр ERP, которому отдан лид; `discarded_kind` пуст.
    handed_to_partner: "HandedPartnerOut | None" = None
    # Подтверждение запроса клиенту: канал, итог, причина словами (null — не заводилось).
    confirmation: NoticeOut | None = None
    # Приглашение клиента лида в кабинет: итог, каналы контакта, «повторить другим каналом» (null —
    # клиента нет).
    invitation: InvitationOut | None = None
    # Mail servers return letters to the lead's e-mail (delivery reports); null — nothing known.
    email_undeliverable: EmailUndeliverableOut | None = None
    my_access: LeadMyAccess | None = None


class LeadViewCounts(BaseModel):
    """Lead views with one rule each (LID-1): the list `GET /leads?view=` returns exactly this many
    rows. `team` (LID-4) is `null` when the user holds no zone: the view does not exist for him."""

    waiting: int
    mine: int
    unassigned: int
    overdue: int
    all: int
    closed: int
    team: int | None = None


class LeadPage(BaseModel):
    items: list[LeadOut]
    total: int


class MessageContextOut(BaseModel):
    """Метка документа у сообщения кабинета (CHAT-1): вид, id в ERP и номер."""

    kind: Literal["deal", "quote", "invoice", "act"]
    erp_id: int
    number: str


class MessageMailOut(BaseModel):
    """SEND-TRUE-1: state of the letter of a reply by e-mail (`domain/mail_delivery.py`)."""

    email_log_id: int
    state: MailState
    reason: MailReason | None
    # «Отправить ещё раз» (`POST /mail/sent/{id}/resend`) for the reader.
    can_resend: bool


class MessageOut(BaseModel):
    id: int
    role: str
    text: str
    # Канал беседы сообщения (CHAT-1): `telegram` или `cabinet`.
    channel: str = "telegram"
    # Метка документа, со страницы которого клиент написал в кабинете; null — нет.
    context: MessageContextOut | None = None
    # Имя контакта, написавшего в кабинете; у прочих сообщений — null.
    author_name: str | None = None
    # Вложения сообщения по порядку: `kind`, `name`, `mime`, `size`, `stored` (файл сохранён),
    # `too_large`/`note` (почему не сохранён). Ключа хранилища нет (D1-8, B-014): файл отдаёт только
    # `GET /leads/{lead_id}/messages/{message_id}/attachments/{index}` по номеру в этом списке.
    attachments: list[dict[str, Any]]
    sent_by_user_id: int | None
    created_at: datetime
    meta: dict[str, Any]
    # Letter of a reply by e-mail; null - not a letter.
    mail: MessageMailOut | None = None


class NoteOut(BaseModel):
    id: int
    user_id: int | None
    text: str
    visible_to_bot: bool
    created_at: datetime


class InboxResponse(BaseModel):
    escalations: list[LeadOut]
    mine: list[LeadOut]
    unassigned: list[LeadOut]


class ReturnToBot(BaseModel):
    note: str | None = Field(default=None, max_length=4000)


class Snooze(BaseModel):
    until: datetime


class Assign(BaseModel):
    user_id: int


RequestType = Literal["goods", "services", "project", "other"]


class HandOver(BaseModel):
    """«Передать менеджеру» (D17G-1): кому, записка (обязательна), тип обращения (необязателен)."""

    user_id: int = Field(gt=0)
    note: str = Field(min_length=1, max_length=2000)
    request_type: RequestType | None = None


class TeamMember(BaseModel):
    """Сотрудник в выборе («кому передать лида», «исполнитель зоны»): без почты, телефона, ролей."""

    id: int
    full_name: str
    # Первые буквы имени и фамилии (до двух, заглавные); нет имени — первая буква почты (D1-8).
    initials: str = Field(max_length=3)
    position: str | None = None


class Close(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)
    # Сделка лида (ADR-0019): сумма — необязательно; причина отказа — из справочника «Настроек».
    amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    lost_reason: str | None = Field(
        default=None,
        max_length=120,
        description="Код причины из `reasons` окна «Закрыть»; подпись прежней версии принимается",
    )


class NoteCreate(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    visible_to_bot: bool = False


class Reply(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=4000)
    # Структурное тело письма (MAIL-ED2): по почте уходит HTML- и текстовой частью из одного
    # дерева; без `body` — простой `text` (Telegram, кабинет, прежние клиенты).
    body: InboundMailReplyBody | None = None
    # Ключ повтора от экрана (D1-1): тот же ключ — тот же ответ, второго сообщения клиенту нет.
    client_message_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
    # Копия ответа по почте (CONV-1): ровно тот список, что экран показал в «Копия: …»; не передан
    # или пустой — без копии (сотрудник не видел других адресов). Адрес не из писем лида с
    # подтверждённым отправителем — 422 `cc`. Мессенджер и кабинет без копии.
    cc: list[str] | None = Field(default=None, max_length=20)
    # Канал, который экран показал сотруднику (`reply_via` карточки). Канал при отправке другой
    # (клиент написал иначе, пока сотрудник набирал) — 409 `reply_channel_changed`, ничего не шлём.
    via: Literal["telegram", "cabinet", "email"] | None = None
    # Подпись письма (SIG-1): набор строк по выбору сотрудника, перекрывает правило «кому какой
    # набор» (`mail_signature.rules`); не передан — набор выбирает правило. Только для письма.
    signature_set: Literal["company", "direct"] | None = None

    @model_validator(mode="after")
    def _has_content(self) -> "Reply":
        if self.text is None and self.body is None:
            raise ValueError("text or body is required")
        return self


class AssistRequest(BaseModel):
    """ИИ-помощь при ответе (Q-019): `draft` — черновик, `improve` — правка текста `text`."""

    mode: Literal["draft", "improve"]
    text: str | None = Field(default=None, max_length=4000)


class AssistOut(BaseModel):
    """Текст для поля ответа (клиенту не отправляется). `notice`: `numbers_removed` — из
    черновика убраны предложения с числами не из базы знаний; `new_numbers` — правка добавила
    числа, возвращён исходный текст."""

    text: str
    cost_usd: float | None = None
    notice: Literal["numbers_removed", "new_numbers"] | None = None


class ActionResult(BaseModel):
    ok: Literal[True] = True
    id: int | None = None


class PhoneRequestOut(BaseModel):
    """«Запросить номер» (КАН-4): `sent` — просьба ушла каналом `channel`; иначе `reason` — номер
    уже есть (`phone_known`) или клиента просили недавно (`recent`)."""

    sent: bool
    channel: Literal["telegram", "email"] | None = None
    reason: Literal["phone_known", "recent"] | None = None


class BotLinkOut(BaseModel):
    """Подписанная ссылка на бота для этого лида (КАН-5, 14 дней)."""

    url: str


class HandToPartner(BaseModel):
    """«Передан партнёру» (LEAD-CLOSE-2). Партнёр обязателен: BFF уже проверил по ERP, что это
    контрагент с ролью партнёра; CRM хранит только внешний id, имя для карточки и комментарий."""

    model_config = ConfigDict(extra="forbid")

    partner_company_id: int = Field(gt=0)
    partner_name: str = Field(min_length=1, max_length=255)
    comment: str | None = Field(default=None, max_length=500)


class Discard(BaseModel):
    """«Спам», «Тест», «Дубль» (LH-1). Дубль указывает на лид, который остаётся; для остальных
    `duplicate_of` не нужен."""

    kind: Literal["spam", "test", "duplicate"]
    duplicate_of: int | None = Field(default=None, gt=0)


class LeadContactsPatch(BaseModel):
    """Правка контактов лида (LH-1): названные поля меняются, пропущенные не трогаются; пустой
    `phone`, `email` или `company` очищает поле, пустое имя — ошибка."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=255)
    company: str | None = Field(default=None, max_length=255)


class ContactDuplicate(BaseModel):
    """Другой лид или клиент с тем же номером или почтой — предупреждение, не отказ."""

    kind: Literal["lead", "client"]
    id: int
    name: str
    field: Literal["phone", "email"]


class ContactsResult(ActionResult):
    duplicates: list[ContactDuplicate] = Field(default_factory=list)


class CloseOptions(BaseModel):
    """Что нужно окну «Закрыть» (LH-1): причины отказа из «Настроек» и решает ли итог ERP."""

    reasons: list[CloseReasonOption] = Field(
        default_factory=list, description="Причины отказа: справочник ERP, значения «для лида»"
    )
    lost_reasons: list[str] = Field(
        description="Устарело: русские подписи `reasons`, остаётся для клиентов прежней версии",
    )
    won_by_erp: bool
