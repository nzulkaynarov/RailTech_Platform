"""Модели «Клиенты · Ждут ответа» (контракт platform-bff.yaml 0.22.0, тег `messages`, D1-1).

Ответы собираются из ответов CRM (`crm_models`): очередь `GET /inbox` с запиской передачи (CRM-06),
карточка лида, переписка, заметки, команда. BFF переводит словарь (режим `owner_mode` CRM → `bot` /
`waiting` / `manager`, номер лида `L-NNNN`, сотрудник — `PersonRef`) и прячет то, что экрану не
нужно и не должно уйти в браузер: ключи хранилища вложений, служебные пометки причины (`dialog:
…`). Решения — у CRM.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.feeds.models import PersonRef
from app.schemas_inbound_mail import InboundMailReplyBody
from app.schemas_mail_delivery import ThreadMail

Language = Literal["ru", "uz", "en"]
OwnerMode = Literal["bot", "waiting", "manager"]
InboxGroup = Literal["handoff", "mine", "unassigned"]
Priority = Literal["hot", "warm", "info"]
HandoffState = Literal["open", "taken", "snoozed"]
# Тип обращения при «Передать менеджеру» (D17G-1)
LeadRequestType = Literal["goods", "services", "project", "other"]
ReplyBlocked = Literal[
    "no_consent", "no_email_consent", "email_undeliverable", "phone_only", "no_contact"
]
Author = Literal["lead", "bot", "manager", "system"]
Timeline = Literal["<1m", "<3m", "<12m", ">12m"]
DecisionRole = Literal["decision_maker", "influencer", "researcher"]

CLIENT_MESSAGE_ID = r"^[A-Za-z0-9_-]{8,64}$"


class HandoffFacts(BaseModel):
    interest: list[str] = Field(default_factory=list)
    timeline: Timeline | None = None
    decision_role: DecisionRole | None = None
    budget_hint: str | None = None
    company: str | None = None
    company_size: str | None = None
    region: str | None = None


class HandoffNote(BaseModel):
    request: str | None
    facts: HandoffFacts
    last_message: str | None


class HandoffInfo(BaseModel):
    priority: Priority
    state: HandoffState
    reasons: list[str]
    reason_text: str | None
    recommendation: str | None
    created_at: datetime
    sla_due_at: datetime | None
    snoozed_until: datetime | None
    taken_by: PersonRef | None
    # «Передать менеджеру» первой линией (D17G-1): кто передал и тип обращения; бот — `None`
    handed_by: PersonRef | None = None
    request_type: LeadRequestType | None = None


class MessageInboxItem(BaseModel):
    lead: str
    name: str
    group: InboxGroup
    language: Language
    channel: str
    unread: bool
    last_message_at: datetime | None
    assigned: PersonRef | None
    handoff: HandoffInfo | None
    note: HandoffNote


class MessageInbox(BaseModel):
    items: list[MessageInboxItem]


class ConversationContacts(BaseModel):
    telegram: str | None
    phone: str | None
    email: str | None
    company: str | None


class LeadAccess(BaseModel):
    """Что CRM разрешает этому сотруднику с лидом (LEAD-CLOSE-PATH): окно «Закрыть» показывает
    ровно это. `led_by` — кто ведёт лида, когда это другой человек: в истории будет
    «закрыл … (вёл …)»."""

    close: bool
    discard: bool
    take: bool
    # RESP-1: ответ без отдельного «Взять» — решает та же CRM, что и сам ответ.
    reply: bool = False
    # «Передать коллеге»: владелец, заместитель, держатель возможности или зоны владельца.
    reassign: bool = False
    create_request: bool = False
    edit: bool = False
    # RESP-1: «Отложить» и «Вернуть боту» — то же решение CRM, что у самих действий.
    snooze: bool = False
    return_to_bot: bool = False
    hand_over: bool = False
    led_by: PersonRef | None = None
    # Кто может то, чего нельзя вам: владелец лида и держатели возможности (имена для подсказки).
    who_can: list[PersonRef] = []
    # «Клиент получит»: что уйдёт клиенту по кнопке «Запросить номер»; null — ничего.
    request_phone_notice: str | None = None


class LeadLetter(BaseModel):
    """The letter the lead was made from: subject and the id for «Открыть письмо» — no body."""

    id: int
    subject: str


class ConversationCard(BaseModel):
    lead: str
    name: str
    language: Language
    channel: str
    # Куда уйдёт ответ — канал последнего сообщения клиента (CHAT-1); `None` — клиент не писал
    reply_channel: str | None
    # Куда уйдёт ответ на деле (CH-1): считает CRM; `None` — отвечать некуда (`reply_blocked`)
    reply_via: str | None
    reply_blocked: ReplyBlocked | None
    # «Вернуть боту» имеет смысл, только если у лида есть чат Telegram
    can_return_to_bot: bool
    owner_mode: OwnerMode
    assigned: PersonRef | None
    consent_given_at: datetime | None
    contacts: ConversationContacts
    facts: HandoffFacts
    request: str | None
    # Лид из письма: тема и ссылка на письмо вместо копии текста; `None` — лид не из письма
    letter: LeadLetter | None = None
    # Копия ответа по почте (CONV-1): адреса последнего письма клиента без наших; пусто — копии нет
    reply_cc: list[str] = Field(default_factory=list)
    handoff: HandoffInfo | None
    client_in_erp: bool
    # LEAD-CLOSE-PATH: права на лида решает CRM; `None` — CRM их не прислала (старый ответ)
    my: LeadAccess | None = None


class ThreadAttachment(BaseModel):
    index: int
    name: str
    mime: str
    size: int | None
    url: str | None
    # Почему файл не сохранён (слова CRM: «файл больше 20 МБ …»); сохранённый — `None`
    note: str | None = None


class MessageContext(BaseModel):
    """Метка документа у сообщения из кабинета (CHAT-1): «КП KP-2026-0042»."""

    kind: Literal["deal", "quote", "invoice", "act"]
    number: str


class ThreadLetter(BaseModel):
    """Письмо клиента в переписке (CONV-1): текст письма — `ThreadMessage.text` без цитаты и
    подписи, здесь — тема, отправитель, копия и свёрнутая цитата. Из входящей почты, не копия."""

    mail_id: int
    subject: str
    from_email: str
    from_name: str | None = None
    cc: list[str] = Field(default_factory=list)
    quote: str | None = None
    # Отправитель не подтверждён (SPF/DKIM/DMARC): `unverified` — проверка не прошла, `unknown` —
    # проверить нельзя; у подтверждённого — null
    sender_check: Literal["unverified", "unknown"] | None = None


class ThreadMessage(BaseModel):
    id: int
    author: Author
    author_name: str | None
    # Ответил заместитель — владелец лида, за которого он ответил (CRM `meta.on_behalf_of_user_id`)
    on_behalf_of_name: str | None = None
    text: str
    created_at: datetime
    attachments: list[ThreadAttachment]
    delivery: Literal["sending", "unconfirmed"] | None = None
    # Канал сообщения (`telegram` | `cabinet`) и метка документа из кабинета (CHAT-1)
    channel: str = "telegram"
    context: MessageContext | None = None
    # Письмо клиента (`channel = email`): тема, отправитель, копия, цитата; у прочих — `None`
    letter: ThreadLetter | None = None
    # SEND-TRUE-1: состояние письма ответа по почте; у прочих — `None`
    mail: ThreadMail | None = None


class TeamNote(BaseModel):
    id: int
    author_name: str | None
    text: str
    created_at: datetime
    visible_to_bot: bool


class ConversationThread(BaseModel):
    items: list[ThreadMessage]
    notes: list[TeamNote]
    has_more: bool


class ReplyIn(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=4000)
    # MAIL-ED2: структурное тело ответа по почте (редактор письма); без него — простой `text`
    body: InboundMailReplyBody | None = None
    client_message_id: str = Field(pattern=CLIENT_MESSAGE_ID)
    # Копия ответа по почте (CONV-1): ровно тот список, что экран показал («Копия: …»); без `cc` или
    # `[]` — без копии
    cc: list[str] | None = Field(default=None, max_length=20)
    # Канал ответа, который показал экран (`reply_via` карточки): другой при отправке — 409
    # `reply_channel_changed`, письмо не уходит
    via: Literal["telegram", "cabinet", "email"] | None = None
    # SIG-1: подпись письма по выбору сотрудника; перекрывает правило «кому какой набор» CRM,
    # без него набор выбирает правило
    signature_set: Literal["company", "direct"] | None = None

    @model_validator(mode="after")
    def _has_content(self) -> "ReplyIn":
        if self.text is None and self.body is None:
            raise ValueError("text or body is required")
        return self


class SentMessage(BaseModel):
    id: int


class TeamNoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class AssistIn(BaseModel):
    mode: Literal["draft", "improve"]
    text: str | None = Field(default=None, max_length=4000)


class AssistSuggestion(BaseModel):
    text: str
    notice: Literal["numbers_removed", "new_numbers"] | None


class HandOverIn(BaseModel):
    user_id: str = Field(pattern=r"^\d{1,12}$")
    note: str = Field(min_length=1, max_length=2000)
    request_type: LeadRequestType | None = None


class LeadManagerList(BaseModel):
    items: list[PersonRef]


class ReturnToBotIn(BaseModel):
    note: str | None = Field(default=None, max_length=4000)
