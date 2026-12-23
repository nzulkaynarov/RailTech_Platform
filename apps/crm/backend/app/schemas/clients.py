"""DTO клиентов, документов, привязки Telegram и сервисных запросов (Фаза 6)."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.consent import ConsentMethod
from app.schemas.notices import EmailUndeliverableOut, InvitationOut

DocType = Literal["contract", "proposal", "letter", "invoice", "act", "other"]


class DoNotWorkOut(BaseModel):
    """Отметка «Не работать» (Х-8): проекция компании ERP, факты как есть."""

    reason: str
    set_by: str | None
    set_at: datetime
    until: date | None


class ClientOut(BaseModel):
    id: int
    name: str
    inn: str | None
    segment: str | None
    owner_user_id: int | None
    is_active: bool
    notes: str | None
    created_at: datetime
    erp_company_id: int | None = None
    # Передача в бэк-офис идёт задачей после коммита (FIX-31): состояние и код причины ошибки.
    erp_handoff_status: Literal["pending", "done", "failed"] | None = None
    erp_handoff_error: str | None = None
    # Х-8: у компании в ERP стоит «Не работать» — действующая отметка; `None` — работаем
    do_not_work: DoNotWorkOut | None = None
    # ТЕСТ-1: тестовая компания (проекция ERP); в рабочих списках её нет, видна по `?test=only`
    is_test: bool = False


class ClientListItem(ClientOut):
    """Строка списка клиентов: открытые сделки и последнее сообщение по любому лиду клиента."""

    open_deals: int
    last_activity_at: datetime | None


class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    inn: str | None = Field(default=None, max_length=32)
    segment: str | None = Field(default=None, max_length=64)


class ClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    inn: str | None = Field(default=None, max_length=32)
    segment: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=4000)
    is_active: bool | None = None
    owner_user_id: int | None = None


class IdentityOut(BaseModel):
    # id привязки: по нему контакт (`telegram_identity_id`) находит свой Telegram (W16-D1-2b)
    id: int | None = None
    tg_user_id: int
    tg_username: str | None
    tg_first_name: str | None
    lead_id: int | None
    verified_at: datetime | None
    verified_by_user_id: int | None


class LinkTelegram(BaseModel):
    tg_user_id: int = Field(gt=0)


class DocumentOut(BaseModel):
    id: int
    client_id: int
    type: str
    title: str
    number: str | None
    doc_date: date | None
    filename: str
    mime: str
    size_bytes: int
    extract_status: str
    is_visible_to_client: bool
    created_at: datetime


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    type: DocType | None = None
    number: str | None = Field(default=None, max_length=64)
    doc_date: date | None = None
    is_visible_to_client: bool | None = None


class AccessOut(BaseModel):
    id: int
    document_id: int
    accessed_by_type: str
    accessed_by_id: int | None
    tg_user_id: int | None
    created_at: datetime


class ServiceRequestOut(BaseModel):
    id: int
    lead_id: int | None
    summary: str
    status: str
    resolution: str | None = None
    closed_at: datetime | None = None
    created_at: datetime


class ServiceRequestItem(ServiceRequestOut):
    """Строка общего списка запросов (Q-017): с клиентом, чтобы открыть карточку."""

    client_id: int
    client_name: str


class ServiceRequestClose(BaseModel):
    resolution: str = Field(min_length=1, max_length=2000)


class LeadBrief(BaseModel):
    id: int
    display_name: str
    stage: str
    created_at: datetime
    # Последнее сообщение лида — «Переписка» карточки клиента Платформы (W16-D1-2b)
    last_lead_msg_at: datetime | None = None
    # Контакт клиента, который и есть человек этого лида (тот же сопоставитель, что у заявки)
    contact_id: int | None = None
    # Человека лида можно добавить в контакты: не контакт и есть канал связи
    can_add_contact: bool = False


class MoneyOut(BaseModel):
    """Сумма в одной валюте (`Money` контракта ERP): строка с двумя знаками и код ISO 4217."""

    amount: str
    currency: str


class ClientReceivablesOut(BaseModel):
    """Долг клиента по валютам из ERP (шов 0.3.0, Q-FIX30-2), без пересчёта по курсу.

    `ok` — ответ получен: пустой список — долга нет. `unavailable` — блок не показываем (ERP не
    настроена, не отвечает, ограничила частоту или не присылает поле); `reason` — для подсказки.
    """

    status: Literal["ok", "unavailable"]
    receivables: list[MoneyOut]
    reason: str | None = None
    retry_after_s: int | None = None


class PartnerRequestContact(BaseModel):
    full_name: str
    email: str


class PartnerRequestOut(BaseModel):
    """Партнёр из ERP, похожий на этого клиента: ждёт решения менеджера (PART-CRM).

    Совпадение по ИНН или паре «страна + рег. номер» не привязывает клиента само: менеджер
    подтверждает («Это та же компания») или заводит нового клиента.
    """

    id: int
    erp_company_id: int
    company_name: str
    matched_by: str
    contacts: list[PartnerRequestContact]
    created_at: datetime
    # true: компания из заявки сотрудника (IMP-2E), не партнёр — экран не называет её так
    request: bool = False


class ClientDetail(ClientOut):
    # Партнёры ERP, ждущие подтверждения менеджера (PART-CRM).
    partner_requests: list[PartnerRequestOut] = []
    # Приглашение в кабинет: итог последней попытки, каналы контакта, действие «повторить» (D1-9).
    invitation: InvitationOut | None = None
    identities: list[IdentityOut]
    candidates: list[IdentityOut]
    leads: list[LeadBrief]
    service_requests: list[ServiceRequestOut]


class MakeCustomer(BaseModel):
    client_id: int | None = None
    new_client_name: str | None = Field(default=None, max_length=255)


class ConsentRecord(BaseModel):
    """«Согласие получено» (D-8): как лид дал согласие и необязательный комментарий для аудита."""

    method: ConsentMethod
    comment: str | None = Field(default=None, max_length=500)


class ConsentResult(BaseModel):
    ok: Literal[True] = True
    # False — согласие уже было отмечено или дано лидом самим: ничего не изменилось.
    recorded: bool


class ContactOut(BaseModel):
    id: int
    full_name: str
    position: str | None
    phone_e164: str | None
    email: str | None
    telegram_identity_id: int | None
    is_primary: bool
    note: str | None
    created_at: datetime
    # Предпочитаемый канал связи и приглашения в кабинет (D1-9); null — по тому, что у контакта
    # есть.
    preferred_channel: Literal["telegram", "email", "both"] | None = None
    # Mail servers return letters to this e-mail (delivery reports); null — nothing known.
    email_undeliverable: EmailUndeliverableOut | None = None


class ContactSuggestion(BaseModel):
    """Подтверждённый Telegram-аккаунт клиента с номером, которого ещё нет среди контактов."""

    telegram_identity_id: int
    tg_user_id: int
    tg_username: str | None
    full_name: str
    phone_e164: str


class ClientContacts(BaseModel):
    contacts: list[ContactOut]
    suggestions: list[ContactSuggestion]


class ContactIn(BaseModel):
    """Телефон — в любом виде с кодом страны, сервер приводит к E.164; пустая строка — нет."""

    full_name: str = Field(min_length=1, max_length=255)
    position: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    is_primary: bool = False
    note: str | None = Field(default=None, max_length=2000)
    telegram_identity_id: int | None = Field(default=None, gt=0)
    preferred_channel: Literal["telegram", "email", "both"] | None = None
    #: Правка: какие данные человека сотрудник изменил; без него — те, что отличаются от записанных
    edited_fields: list[Literal["full_name", "position", "email", "phone"]] | None = None


class ContactCreateIn(ContactIn):
    """Новый контакт. Человек, уже известный компании (тот же телефон, почта или Telegram), —
    409 `contact_matches_existing`; `new_person` — сотрудник выбрал «другой человек»."""

    new_person: bool = False
