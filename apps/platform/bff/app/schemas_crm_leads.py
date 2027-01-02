"""Модели «Клиенты · Лиды», «Клиенты · Клиенты» и «+ Создать заявку» (контракт platform-bff.yaml,
теги `leads`, `clients`, `requests`, W16-D1-2b).

Ответы собираются из ответов CRM: страница лидов `GET /leads`, карточка лида с последними
сообщениями, клиенты, карточка клиента 360° (контакты, лиды, заявки и проекты, документы),
приглашение в кабинет (D1-9), итог «Создать заявку» и «Повторить отправку в ERP». BFF переводит
словарь (номер лида `L-NNNN`, сотрудник — `PersonRef`, шаг пути и «что видит клиент» по стадии
ERP) и не отдаёт браузеру лишнего; решения — у CRM.
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.feeds.models import PersonRef, SourceState, StepCode
from app.schemas_crm_messages import (
    ConversationContacts,
    HandoffFacts,
    HandoffInfo,
    Language,
    LeadAccess,
    LeadLetter,
    ReplyBlocked,
)
from app.schemas_do_not_work import DoNotWork
from app.schemas_supplier_access import CounterpartyRoleState
from app.test_tag import TestTagged

LeadTab = Literal["all", "new", "dialog", "wants_quote", "client"]
LeadScope = Literal["all", "mine", "overdue"]
# ЛИД-2/ЛИД-4: виды списка лидов — те же, что считает CRM `/leads/view-counts`.
LeadView = Literal["waiting", "mine", "unassigned", "overdue", "all", "closed", "team"]
LeadPlatformStatus = Literal[
    "new", "dialog", "wants_quote", "no_answer", "client", "lost", "handed_partner"
]
NoticeStatus = Literal["queued", "sent", "failed", "skipped"]
InviteChannel = Literal["email", "telegram", "both"]
ConsentMethod = Literal["phone", "email", "paper"]
Transfer = Literal["pending", "done", "failed"]
Urgency = Literal["normal", "urgent"]
#: PARTNER-GUARD: компания на пути партнёра — заявка, приглашён или действует, поставщик
PartnerHint = Literal["application", "partner", "supplier"]
ContactChannel = Literal["telegram", "phone", "email"]
DocumentType = Literal["contract", "proposal", "letter", "invoice", "act", "other"]
ClientSees = Literal[
    "in_work",
    "awaiting_decision",
    "contract_preparing",
    "contract_review",
    "contract_signing",
    "awaiting_payment",
    "checking_payment",
    "fulfilling",
    "awaiting_acceptance",
    "done",
    "rejected",
    "quote_expired",
]

RequestStatus = Literal["new", "in_progress", "quoted", "closed"]

LEAD_PATTERN = r"^[Ll]-?\d{1,9}$"
UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


# --- лиды -----------------------------------------------------------------------------------------


class LostReasonNames(BaseModel):
    ru: str
    uz: str
    en: str


class LeadRow(TestTagged):
    lead: str
    name: str
    status: LeadPlatformStatus
    channel: str
    language: Language
    assigned: PersonRef | None
    need: str | None
    last_message_at: datetime | None
    # LEADS-WAIT-1: since when the client waits for our answer (CRM's rule); null - not waiting.
    waiting_since: datetime | None
    unread: bool
    handoff_open: bool
    # RESP-1: «Взять» в строке — ответ CRM (одно правило `lead_acting`), экран сам не решает.
    take: bool = False
    # RESP-1: «Разобрать» (первая линия) и «Создать заявку» в строке — ответы CRM (`decide`).
    hand_over: bool = False
    create_request: bool = False
    overdue: bool
    client_id: int | None
    # Компания, к которой относится лид (КОНТР-1а): известный контакт или привязанный клиент.
    company: str | None = None
    # Закрытый лид отброшен как спам, тест или дубль: итог в «Закрытых» — по нему, не «Отказ».
    discarded: Literal["spam", "test", "duplicate"] | None = None
    lost_reason: str | None = None
    lost_reason_code: str | None = None
    lost_reason_names: LostReasonNames | None = None


class LeadViewCounts(BaseModel):
    """Числа видов списка лидов (CRM `/leads/view-counts`): одно правило со списком и «Главной»."""

    waiting: int = Field(ge=0)
    mine: int = Field(ge=0)
    unassigned: int = Field(ge=0)
    overdue: int = Field(ge=0)
    all: int = Field(ge=0)
    closed: int = Field(ge=0)
    # ЛИД-4: лиды людей из зон, которые держит сотрудник; `null` — зоны нет, вида «Команда» нет.
    team: int | None = Field(default=None, ge=0)


class LeadPage(BaseModel):
    items: list[LeadRow]
    total: int


class LeadMessagePreview(BaseModel):
    author: Literal["lead", "bot", "manager", "system"]
    text: str
    at: datetime


BounceReason = Literal["domain_not_found", "mailbox_not_found", "mailbox_full", "rejected", "other"]


class EmailProblem(BaseModel):
    """Mail servers return letters to this address (delivery reports): reason code and date."""

    reason: BounceReason
    at: datetime


class LeadNotice(BaseModel):
    channel: str | None
    status: NoticeStatus
    sent_at: datetime | None
    error_text: str | None


class ClientInvitation(BaseModel):
    status: NoticeStatus
    channel: str | None
    sent_via: list[str]
    sent_at: datetime | None
    contact_name: str | None
    error_text: str | None
    available_channels: list[InviteChannel]
    suggested_channel: InviteChannel | None
    can_resend: bool
    can_revoke: bool = False
    revoked_at: datetime | None = None


class ClientShort(BaseModel):
    id: int
    name: str
    inn: str | None
    # Х-8: отметка «Не работать» клиента лида — полоса в карточке лида
    do_not_work: DoNotWork | None = None


class PhoneRequestResult(BaseModel):
    """«Запросить номер» (КАН-4): ушла ли просьба и каким каналом; иначе причина."""

    sent: bool
    channel: Literal["telegram", "email"] | None
    reason: Literal["phone_known", "recent"] | None


class LeadBotLink(BaseModel):
    """Подписанная ссылка на бота для лида (КАН-5)."""

    url: str


class LeadConsent(BaseModel):
    given_at: datetime | None
    method: ConsentMethod | None


class LeadFirstResponse(BaseModel):
    due_at: datetime | None
    overdue: bool


class LeadOrigin(BaseModel):
    form: str | None
    page: str | None
    referrer: str | None
    campaign: str | None
    utm_source: str | None
    utm_medium: str | None
    language: Language | None


class LeadRequest(BaseModel):
    """КЛИЕНТ-1: заявка, созданная из лида; `number` — номер в ERP, пока её не приняли, его нет."""

    deal: int
    number: str | None
    transfer: Transfer | None


class HandedToPartner(BaseModel):
    """Исход лида «Передан партнёру»: компания ERP (id строкой, как в карточке контрагента)."""

    company: str
    name: str
    comment: str | None = None


class MessengerHolder(BaseModel):
    contact_id: int
    contact_name: str
    client_name: str


class LeadCard(TestTagged):
    lead: str
    name: str
    status: LeadPlatformStatus
    channel: str
    language: Language
    assigned: PersonRef | None
    contacts: ConversationContacts
    # CH-1: канал ответа решает CRM; `None` — отвечать некуда, причина в `reply_blocked`
    reply_via: str | None = None
    reply_blocked: ReplyBlocked | None = None
    # КАН-1: что клиент выбрал в форме для ответа; `None` — не выбирал
    reply_to: Literal["email", "telegram"] | None = None
    # КАН-4: когда клиента в последний раз просили о номере; `None` — не просили
    phone_requested_at: datetime | None = None
    consent: LeadConsent
    facts: HandoffFacts
    need: str | None
    # Лид из письма: тема и ссылка на письмо вместо копии текста; `None` — лид не из письма
    letter: LeadLetter | None = None
    interest: list[str]
    handoff: HandoffInfo | None
    last_messages: list[LeadMessagePreview]
    client: ClientShort | None
    # Контакт клиента, в котором CRM узнала самого лида; None — лид для компании новый человек
    client_contact: int | None = None
    # Лид называет себя контактом этой компании (набранные данные), это не подтверждено
    unconfirmed_company: str | None = None
    # Мессенджер лида уже у этого контакта: другому контакту отметка его не даст
    messenger_holder: MessengerHolder | None = None
    confirmation: LeadNotice | None
    first_response: LeadFirstResponse
    invitation: ClientInvitation | None
    email_problem: EmailProblem | None = None
    origin: LeadOrigin | None = None
    # LH-1: лид отброшен как спам, тест или дубль (и номер оставшегося лида у дубля)
    discarded: Literal["spam", "test", "duplicate"] | None = None
    duplicate_of: str | None = None
    # Причина отказа, выбранная при закрытии лида (отказом, не спамом/тестом/дублем): текст записи,
    # код значения справочника ERP и его подписи на трёх языках (нет кода — текст как есть)
    lost_reason: str | None = None
    lost_reason_code: str | None = None
    lost_reason_names: LostReasonNames | None = None
    # ЛП-1: лид передан как партнёр — номер заявки кандидата в ERP («Заявки партнёров»)
    partner_application: int | None = None
    # LEAD-CLOSE-2: лид передан партнёру ERP (исход «Передан партнёру»): компания, комментарий
    handed_to_partner: HandedToPartner | None = None
    # КЛИЕНТ-1: заявка этого лида; в карточке вместо «Создать заявку» — «Заявка … создана»
    request: LeadRequest | None = None
    # PARTNER-GUARD: компания лида (по его почте) уже на пути партнёра — мастер предупреждает
    partner_hint: PartnerHint | None = None
    # LEAD-CLOSE-PATH: что CRM разрешает мне с этим лидом (закрыть, отбросить, взять)
    my: LeadAccess | None = None


# --- клиенты --------------------------------------------------------------------------------------


class ClientRow(BaseModel):
    id: int
    name: str
    inn: str | None
    in_erp: bool
    open_requests: int
    last_activity_at: datetime | None
    handoff_status: Transfer | None
    # Х-8: с компанией не работаем (действующая отметка «Не работать»)
    do_not_work: bool = False
    # ТЕСТ-1: тестовая компания — в рабочем списке её нет, видна на вкладке «Тестовые»
    is_test: bool = False
    # ЕД-5: логотип компании ERP (адрес на BFF с версией); `None` — буквы названия
    logo_url: str | None = None
    # КОНТР-1б: компания ERP и её роли с состояниями: тип в списке говорит ERP; `None` — ERP молчит
    company_id: str | None = None
    roles: list[CounterpartyRoleState] | None = None


class ClientList(BaseModel):
    items: list[ClientRow]


class ClientContactView(BaseModel):
    id: int
    name: str
    position: str | None
    phone: str | None
    email: str | None
    telegram: str | None
    channels: list[ContactChannel]
    preferred_channel: InviteChannel | None
    is_primary: bool
    email_problem: EmailProblem | None = None


class ClientLeadLink(BaseModel):
    lead: str
    name: str
    status: LeadPlatformStatus
    last_message_at: datetime | None
    # Контакт клиента, который и есть человек этого лида; None — среди контактов его нет
    contact: int | None = None
    can_add_contact: bool = False


class ClientContactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=1, max_length=255)
    position: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=32)
    new_person: bool = False


class ClientContactCreated(BaseModel):
    id: int


class ClientRequestRow(BaseModel):
    deal: int
    number: str | None
    title: str
    summary: str | None
    step: StepCode
    project: bool
    client_sees: ClientSees
    cabinet_status: RequestStatus | None
    urgency: Urgency | None
    transfer: Transfer | None
    transfer_error: str | None
    created_at: datetime
    letter_file_id: str | None


class ClientDocumentRow(BaseModel):
    id: int
    title: str
    type: DocumentType
    number: str | None
    date: date | None
    visible_to_client: bool


class ClientHandoff(BaseModel):
    status: Transfer | None
    error: str | None


class ClientSources(BaseModel):
    contacts: SourceState
    requests: SourceState
    documents: SourceState


class ClientPartnerContact(BaseModel):
    full_name: str
    email: str


class ClientPartnerRequest(BaseModel):
    """Партнёр из ERP, похожий на клиента: ждёт решения менеджера (PART-CRM)."""

    id: int
    erp_company_id: int
    company_name: str
    matched_by: Literal["inn", "registration_number"]
    contacts: list[ClientPartnerContact]
    created_at: datetime
    # true: компания из заявки сотрудника (импорт), не партнёр — экран не называет её так
    request: bool = False


class PartnerRequestDecision(BaseModel):
    """Итог решения: клиент партнёра (подтверждён найденный или заведён новый)."""

    client_id: int


class ClientCard(BaseModel):
    id: int
    name: str
    inn: str | None
    segment: str | None
    in_erp: bool
    handoff: ClientHandoff
    contacts: list[ClientContactView]
    leads: list[ClientLeadLink]
    requests: list[ClientRequestRow]
    documents: list[ClientDocumentRow]
    invitation: ClientInvitation | None
    partner_requests: list[ClientPartnerRequest]
    sources: ClientSources
    # Контакт клиента в кабинете по правилу ERP (приглашён или входил): от него зависит
    # «В кабинете клиента» или «По ссылке клиент видит»
    in_cabinet: bool = False
    # LOGIN-TRUTH: последний вход контакта компании в кабинет (ERP); None — сам никто не входил
    cabinet_last_login_at: datetime | None = None
    # Х-8: отметка «Не работать» из ERP — полоса «С компанией не работаем» в карточке
    do_not_work: DoNotWork | None = None
    # ТЕСТ-1: тестовая компания (отметка ERP) — нейтральная метка «Тестовая» в карточке
    is_test: bool = False


class InvitationResendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: InviteChannel
    contact_id: int | None = None


# --- «+ Создать заявку» ---------------------------------------------------------------------------


class RequestCompanyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    inn: str | None = Field(default=None, max_length=32)
    # ISO 3166-1 alpha-2: вместе с названием ищет уже заведённую компанию (ЛП-1)
    country: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")


class RequestContactFormIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_id: int | None = None
    full_name: str | None = Field(default=None, max_length=255)
    position: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    use_lead_telegram: bool = False
    # «Это другой человек»: контакт создаётся, даже если канал совпал с контактом (иначе 409)
    new_person: bool = False


class RequestConsentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: ConsentMethod
    comment: str | None = Field(default=None, max_length=500)


class RequestFormIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_key: str = Field(pattern=UUID_PATTERN)
    lead: str | None = Field(default=None, pattern=LEAD_PATTERN)
    client_id: int | None = None
    company: RequestCompanyIn | None = None
    contact: RequestContactFormIn
    summary: str = Field(min_length=1, max_length=5000)
    urgency: Urgency
    # Basis of the request (plan 0.4, FR-9): the letter or request file uploaded to EDS first.
    letter_file_id: str = Field(pattern=UUID_PATTERN)
    consent: RequestConsentIn | None = None
    # PARTNER-GUARD: «Пригласить в кабинет»; false — заявка идёт, приглашение не уходит
    invite: bool = True
    # OUTBOX-INVITE-2: канал, подтверждённый на «Проверке»; CRM отвечает 409, если он изменился
    invite_channel: Literal["email", "telegram", "both"] | None = None


class InviteTargetIn(BaseModel):
    """Поля формы «Создать заявку» без текста и письма: по ним CRM считает получателя."""

    model_config = ConfigDict(extra="forbid")

    lead: str | None = Field(default=None, pattern=LEAD_PATTERN)
    client_id: int | None = None
    company: RequestCompanyIn | None = None
    contact: RequestContactFormIn
    consent: RequestConsentIn | None = None


class InviteTargetView(BaseModel):
    """Кому и каким каналом уйдёт приглашение (считает CRM тем же кодом, что создание заявки)."""

    applies: bool
    name: str | None
    email: str | None
    # «@имя»; null — аккаунт известен боту, имени нет
    telegram: str | None
    channel: Literal["email", "telegram", "both"] | None


class PartnerHandoffIn(BaseModel):
    """ЛП-1, «Кто это?» → «Партнёр»: заявка кандидата из карточки лида.

    Почта не обязательна (ПК-1): хватает телефона или Telegram лида, приглашение в Кабинет
    уйдёт, когда почта появится. Если указана — формат проверяет CRM: `invalid_email` у поля
    `email`."""

    model_config = ConfigDict(extra="forbid")

    company_name: str = Field(min_length=1, max_length=255)
    country: str = Field(default="UZ", pattern=r"^[A-Za-z]{2}$")
    inn: str = Field(default="", max_length=32)
    offer: str = Field(min_length=1, max_length=4000)
    contact_name: str = Field(min_length=1, max_length=255)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=32)


class PartnerHandoffView(BaseModel):
    lead: str
    application: int
    # false — лид уже был передан как партнёр: возвращена первая заявка, второй не заведено
    created: bool


class RequestCreatedView(BaseModel):
    client_id: int
    deal: int
    lead: str | None
    created: bool
    transfer: Transfer


class RequestResolutionView(BaseModel):
    """РЕЗ-1: что будет с заявкой этого сотрудника: форма обещает то, что случится."""

    mode: Literal["always", "never"]
    ready: bool
    reason: Literal["no_crm_mapping", "inactive"] | None = None


class RequestRetriedView(BaseModel):
    deal: int
    client_id: int
    transfer: Transfer


class RequestFileFromMessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead: str = Field(pattern=LEAD_PATTERN)
    message: int = Field(ge=1)
    index: int = Field(ge=0)


class RequestCallNoteCaller(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=200)


class RequestCallNoteIn(BaseModel):
    """Call note as a request basis: from the phone lead, or from the form fields without a lead."""

    model_config = ConfigDict(extra="forbid")

    request_key: str = Field(pattern=UUID_PATTERN)
    lang: Literal["ru", "uz", "en"]
    lead: str | None = Field(default=None, pattern=LEAD_PATTERN)
    #: Consent marked in the form but not yet recorded in CRM (a lead without consent)
    consent: bool = False
    caller: RequestCallNoteCaller | None = None
    need: str | None = Field(default=None, max_length=4000)


class CallNoteFile(BaseModel):
    id: str
    name: str
    content_type: str
    size: int


class CallNoteView(BaseModel):
    id: str
    status: Literal["pending", "ready", "failed"]
    error: str | None
    file: CallNoteFile | None


class LeadIn(BaseModel):
    """«Создать · Лид»: звонок, письмо, рекомендация; нужен телефон или почта — решает CRM."""

    model_config = ConfigDict(extra="forbid")

    source: Literal["phone", "email", "referral"]
    name: str = Field(min_length=1, max_length=255)
    company: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    need: str | None = Field(default=None, max_length=4000)
    language: Language = "ru"


class LeadCreated(BaseModel):
    lead: str


class LeadFileAttached(BaseModel):
    """Файл клиента лежит в переписке лида вложением сообщения `message`."""

    lead: str
    message: int
