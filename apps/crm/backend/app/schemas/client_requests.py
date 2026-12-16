"""«Создать заявку» (CRM-03, W16-D1-2; SPEC-v3 §3.1 шаг 2): тело и ответ действия из лида и из
клиента."""

import uuid
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.domain.consent import ConsentMethod


class RequestCompanyIn(BaseModel):
    """Новый клиент — компания с ИНН (ИНН необязателен: найдётся позже по реквизитам)."""

    name: str = Field(min_length=1, max_length=255)
    inn: str | None = Field(default=None, max_length=32)
    # ISO 3166-1 alpha-2: the search for an existing company uses it together with the name (ЛП-1).
    country: str | None = Field(default=None, min_length=2, max_length=2)


class RequestContactIn(BaseModel):
    """Контакт заявки: существующий контакт клиента (`contact_id`) или новый — имя и хотя бы один
    канал.

    E-mail не обязателен. `use_lead_telegram` — Telegram лида, из которого создаётся заявка,
    становится каналом нового контакта (обычный путь: лид пишет в бота).
    """

    contact_id: int | None = None
    full_name: str | None = Field(default=None, max_length=255)
    position: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    use_lead_telegram: bool = False
    # «Это другой человек»: контакт создаётся, даже если канал совпал с контактом (иначе 409).
    new_person: bool = False

    @model_validator(mode="after")
    def _existing_or_named(self) -> "RequestContactIn":
        if self.contact_id is None and not (self.full_name and self.full_name.strip()):
            raise ValueError("choose a contact or enter a name")
        return self


class RequestConsentIn(BaseModel):
    """Согласие на обработку данных, полученное вне бота (звонок, письмо, бумага) — отметка
    сотрудника (D-8)."""

    method: ConsentMethod
    comment: str | None = Field(default=None, max_length=500)


class RequestCreate(BaseModel):
    """«Создать заявку»: клиент (существующий или новая компания), контакт с каналом, суть,
    срочность, письмо."""

    # Ключ идемпотентности формы (UUID, задаёт клиент — форма «Создать заявку» один раз на
    # открытие): повтор с тем же ключом — та же заявка (200), без второй строки, задачи и письма ВХ.
    request_key: uuid.UUID
    client_id: int | None = None
    company: RequestCompanyIn | None = None
    contact: RequestContactIn
    summary: str = Field(min_length=1, max_length=5000)
    urgency: Literal["normal", "urgent"] = "normal"
    # Основание заявки — письмо на имя директора или файл запроса, загруженный в EDS до заявки
    # (`POST /files` EDS через BFF): id файла EDS. Без основания заявка не создаётся (план 0.4,
    # FR-9): ВХ-письмо в EDS и расчёт ERP иначе начинались с пустого места.
    letter_file_id: uuid.UUID
    consent: RequestConsentIn | None = None
    # PARTNER-GUARD: «Пригласить в кабинет». False — клиент заведён, заявка идёт, приглашение
    # в кабинет не уходит (компания уже подаёт заявку партнёра: «клиентом» её звать нельзя).
    invite: bool = True
    # OUTBOX-INVITE-2: канал, подтверждённый на шаге «Проверка». Если к созданию заявки
    # канал основного контакта другой — 409 `contact_channel_required` с `details.current_channel`,
    # заявка не создаётся.
    invite_channel: Literal["email", "telegram", "both"] | None = None


class InviteTargetIn(BaseModel):
    """Кому и куда уйдёт приглашение: поля формы «Создать заявку» без текста заявки и письма.
    Один из `lead_id`, `client_id`, `company` — как у трёх путей создания заявки."""

    lead_id: int | None = None
    client_id: int | None = None
    company: RequestCompanyIn | None = None
    contact: RequestContactIn
    consent: RequestConsentIn | None = None


class InviteTargetOut(BaseModel):
    """Получатель приглашения так, как его посчитает создание заявки (тот же код, без сохранения).

    `applies = false` — клиент уже в ERP, приглашение не уходит. `channel` — то, что подтверждает
    форма (`invite_channel`); `null` — писать некуда (ни почты, ни Telegram)."""

    applies: bool = True
    name: str | None = None
    email: str | None = None
    # «@имя» аккаунта; `null`, когда аккаунт известен боту, а имени у него нет
    telegram: str | None = None
    channel: Literal["email", "telegram", "both"] | None = None


class RequestCreated(BaseModel):
    """Итог: клиент и заявка CRM; в ERP заявка уходит задачей — `erp_request_status` и номер ЗВ
    появятся позже (`GET /clients/{id}`, события ERP)."""

    client_id: int
    deal_id: int
    lead_id: int | None = None
    erp_request_status: Literal["pending", "done", "failed"] = "pending"
    # False — повтор с тем же `request_key`: заявка уже была создана (ответ 200, а не 201).
    created: bool = True


class RequestRetried(BaseModel):
    """«Повторить отправку в ERP» (B-082): заявка снова `pending`, задача поставлена."""

    deal_id: int
    client_id: int
    erp_request_status: Literal["pending", "done", "failed"] = "pending"
