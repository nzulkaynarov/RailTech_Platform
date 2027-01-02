"""DTO «Подключений»: статус бота без значения токена, смена токена с паролем, каналы, ERP."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.domain.erp_connector import DEFAULT_INTERNAL_ERP_URL
from app.schemas.notices import BounceReason, EmailBounceOut
from app.schemas.settings_profile import BotProfileSettings


class TelegramStatusOut(BaseModel):
    """Значение токена сюда не попадает никогда — только `configured` и `last4`."""

    configured: bool
    source: Literal["db", "env", "none"]
    last4: str | None
    updated_at: datetime | None
    username: str | None
    mode: str
    running: bool
    last_error: str | None
    secrets_enabled: bool
    channel_id: int | None
    channel_title: str | None
    # The bot may lack the «invite users» right in the team channel: join-request links then fail.
    channel_can_invite: bool | None = None


class TelegramTokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr = Field(min_length=20, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=256)


class ChatCandidateOut(BaseModel):
    chat_id: int
    title: str
    chat_type: str
    detected_at: datetime


class ProfilePublishOut(BaseModel):
    """Итог последней публикации профиля в Telegram; `error` — код, текст — на фронте."""

    ok: bool
    at: datetime
    changed: int
    error: Literal["rate_limited", "telegram_error", "bot_not_running"] | None
    retry_after: int | None


class BotProfileOut(BaseModel):
    profile: BotProfileSettings
    # None — с запуска API профиль ещё не публиковался (бот не запущен).
    published: ProfilePublishOut | None


class ErpStatusOut(BaseModel):
    """Коннектор «ERP» (M3-CRM-02): значения секретов не возвращаются — только «задан» и `last4`."""

    configured: bool
    mode: Literal["local", "erp"]
    base_url: str
    base_url_source: Literal["db", "env", "none"]
    token_configured: bool
    token_source: Literal["db", "env", "none"]
    token_last4: str | None
    token_updated_at: datetime | None
    webhook_secret_configured: bool
    webhook_secret_source: Literal["db", "env", "none"]
    webhook_secret_last4: str | None
    webhook_secret_updated_at: datetime | None
    # Ротация без простоя (FIX-35): предыдущий секрет принимается, пока его не сняли.
    webhook_secret_previous_configured: bool
    webhook_secret_previous_source: Literal["db", "env", "none"]
    webhook_secret_previous_last4: str | None
    webhook_secret_previous_updated_at: datetime | None
    secrets_enabled: bool
    # Сопряжение «Подключить ERP» (M3-CRM-10): токен ERP→CRM выдала CRM; `paired` — ключи выданы
    # сопряжением.
    inbound_token_configured: bool = False
    inbound_token_last4: str | None = None
    paired: bool = False
    # Переход после «Обновить ключи»: до какого момента принимается предыдущий секрет вебхуков.
    previous_secret_until: datetime | None = None
    # «Обновить ключи» не доведено до ответа ERP (обрыв связи): повтор отправит ту же тройку.
    rotation_pending: bool = False
    # «Подключить ERP» одной кнопкой: внутренний адрес ERP, доступен ли путь без кода.
    suggested_base_url: str = DEFAULT_INTERNAL_ERP_URL
    bootstrap_available: bool = False


class ErpConnectorIn(BaseModel):
    """Сохранение коннектора: секрет `None` — оставить прежний; пустой адрес выключает коннектор."""

    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(max_length=500)
    service_token: SecretStr | None = Field(default=None, min_length=16, max_length=512)
    webhook_secret: SecretStr | None = Field(default=None, min_length=16, max_length=512)
    # Ротация секрета вебхуков: предыдущий секрет CRM принимает наравне с текущим, пока его не
    # сняли.
    webhook_secret_previous: SecretStr | None = Field(default=None, min_length=16, max_length=512)
    clear_webhook_secret_previous: bool = False
    password: SecretStr = Field(min_length=1, max_length=256)

    @field_validator("service_token", "webhook_secret", "webhook_secret_previous")
    @classmethod
    def _secret_not_blank(cls, value: SecretStr | None) -> SecretStr | None:
        """Сервис сохраняет секрет после `strip()`: из одних пробелов получился бы пустой секрет."""
        if value is not None and len(value.get_secret_value().strip()) < 16:
            raise ValueError("secret must have at least 16 characters besides whitespace")
        return value


class ErpPairIn(BaseModel):
    """«Подключить ERP»: адрес ERP, код из её настроек (необязателен) и пароль админа."""

    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(min_length=1, max_length=500)
    # Пусто — первое сопряжение без кода по общему секрету платформы (ADR-0009), по кнопке админа.
    code: SecretStr | None = Field(default=None, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=256)


class ErpRotateIn(BaseModel):
    """«Обновить ключи»: только пароль админа — новые секреты CRM генерирует сама."""

    model_config = ConfigDict(extra="forbid")

    password: SecretStr = Field(min_length=1, max_length=256)


class ErpCheckOut(BaseModel):
    """Итог «Проверить связь»: ответ ERP `GET /api/integration/v1/health` (схема `Health`) и время.

    `rate_limited` — ERP ответила 429 (лимит сервисного токена, шов 0.3.0): это статус, не ошибка;
    `retry_after_s` — через сколько секунд повторить, остальные поля пробы тогда пусты.
    """

    status: Literal["ok", "degraded", "rate_limited"]
    version: str | None = None
    migrations_applied: bool | None = None
    queue_alive: bool | None = None
    checked_at: datetime
    latency_ms: int | None = None
    retry_after_s: int | None = None


class ErpPairingOut(BaseModel):
    """Итог сопряжения или ротации: состояние коннектора и «Проверить связь», сделанная сразу после.

    Сопряжение удалось, даже если проверка не прошла: тогда `check` пуст, а `check_error` — подкод
    причины (`erp_unauthorized`, `erp_unavailable`, …) для понятной подсказки.
    """

    status: ErpStatusOut
    check: ErpCheckOut | None
    check_error: str | None


Source = Literal["db", "env", "none"]
EmailStatus = Literal["queued", "sent", "failed", "skipped_no_smtp"]


class SmtpReadyOut(BaseModel):
    """Почта настроена (D17G-2): только признак, без адреса сервера и логина — любому сотруднику."""

    configured: bool


class SmtpStatusOut(BaseModel):
    """Коннектор «Почта» (M3-CRM-08): пароль не возвращается — только «задан» и `last4`."""

    configured: bool
    host: str
    port: int
    security: Literal["starttls", "ssl", "none"]
    from_email: str
    from_name: str
    settings_source: Source
    username: str
    username_source: Source
    password_configured: bool
    password_source: Source
    password_last4: str | None
    password_updated_at: datetime | None
    secrets_enabled: bool
    # СЦ-3: письма и приглашения в кабинет, не ушедшие, пока почта не была настроена, — их можно
    # отправить сейчас (`POST /smtp/missed`).
    missed: int = Field(default=0, ge=0)
    # Письма документов (КП, с вложением), не ушедшие без почты: в пачку не входят,
    # документ отправляют из его карточки.
    documents_missed: int = Field(default=0, ge=0)


class SmtpMissedItem(BaseModel):
    """A letter or a portal invitation that waits for «Отправить»; `id` is its journal row."""

    id: int
    kind: str = Field(description="Purpose code, the same as in the delivery journal")
    to_email: str = Field(description="Where it goes now; empty - the contact has no e-mail")
    to_name: str | None
    subject: str
    created_at: datetime
    previous_email: str | None = Field(
        description="The address of the old letter, when the contact's one changed"
    )
    link_expired: bool = Field(description="The link in the letter no longer works")
    unreadable: bool = Field(description="The kept text does not open: it can only be dropped")


class SmtpMissedKind(BaseModel):
    kind: str
    count: int = Field(ge=1)


class SmtpMissedListOut(BaseModel):
    """The waiting batch (MAIL-MISSED-LIST-1): what «Отправить» can take, and the count by kind."""

    items: list[SmtpMissedItem]
    kinds: list[SmtpMissedKind]


class SmtpMissedIn(BaseModel):
    """The letters the person saw and chose: journal ids of the batch."""

    ids: list[int] = Field(min_length=1, max_length=5000)


class SmtpMissedCancelledOut(BaseModel):
    cancelled: int = Field(ge=0)


class SmtpMissedFailure(BaseModel):
    id: int
    to_email: str
    reason: str = Field(description="Code: why it was not issued")


class SmtpMissedOut(BaseModel):
    """Пропущенные письма снова в очереди (СЦ-3): сколько писем и приглашений принято."""

    queued: int = Field(ge=0)
    failed: list[SmtpMissedFailure] = Field(
        description="Invitations that were not issued: they keep waiting"
    )


class SmtpConnectorIn(BaseModel):
    """Сохранение коннектора: логин/пароль `None` — оставить прежние; пустой хост выключает."""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(max_length=253)
    port: int = Field(default=587, ge=1, le=65535)
    security: Literal["starttls", "ssl", "none"] = "starttls"
    from_email: str = Field(default="", max_length=255)
    from_name: str = Field(default="", max_length=120)
    username: str | None = Field(default=None, max_length=255)
    smtp_password: SecretStr | None = Field(default=None, min_length=1, max_length=512)
    password: SecretStr = Field(min_length=1, max_length=256)


class SmtpCheckOut(BaseModel):
    """Итог «Проверить связь»: приветствие сервера, выполнен ли вход, время ответа."""

    server: str
    authenticated: bool
    latency_ms: int


class EmailLogItem(BaseModel):
    """Строка журнала доставки; тела письма (временного пароля, ссылок входа) в журнале нет.

    `source` — система-источник: свои письма CRM или запросы ERP и EDS по шине (W18A-P1);
    `purpose` — назначение (код шаблона отправителя), `attachments` — число вложений.
    """

    id: int
    to_email: str
    subject: str
    template: str
    lang: str
    status: EmailStatus
    error: str | None
    attempts: int
    user_id: int | None
    requested_by: int | None
    created_at: datetime
    sent_at: datetime | None
    source: Literal["crm", "erp", "eds"]
    purpose: str | None
    attachments: int
    # Delivery report of the letter (the server accepted it, then returned it); null — none.
    bounce: EmailBounceOut | None = None
    # The address that report is about (the recipient or a copy).
    bounce_address: str | None = None
    # Set when the report is final for the recipient: the letter did not reach them.
    refusal_reason: BounceReason | None = None
    # An employee dropped the waiting letter («Не отправлять»): it was not sent.
    cancelled_at: datetime | None = None
    cancelled_by_name: str | None = None


class EmailQueuedOut(BaseModel):
    """Письмо поставлено в очередь: номер строки журнала, адрес получателя, статус."""

    email_log_id: int
    to_email: str
    status: EmailStatus


class OffsiteCheckOut(BaseModel):
    """Итог «Проверить» внешней копии (OPS-GDRIVE-2, OPS-YADISK): `reason` — `ok` или что исправить.

    Google Drive: `key_rejected`, `drive_api_disabled`, `folder_not_found`, `not_folder`,
    `not_shared_drive`, `read_only`. Яндекс Диск: `auth_failed` (логин или пароль приложения не
    приняты), `not_app_password` (введён не пароль приложения), `webdav_forbidden` (доступ по WebDAV
    закрыт администратором Яндекс 360), `not_folder`, `no_space`. `network` — сервис не ответил."""

    ok: bool
    reason: str
    folder_name: str | None
    checked_at: datetime


class OffsiteStatusOut(BaseModel):
    """Внешняя копия бэкапов: выбранный провайдер (`gdrive` или `yandex`) и его настройка.

    Секреты не возвращаются: у Google — адрес аккаунта и `key_suffix` (последние 4 символа ID
    ключа),
    у Яндекса — логин и `app_password_configured` (пароль приложения задан, без символов).
    `delivered_at` и `last_check` — выбранного провайдера; `default_folder_path` — папка на Диске
    по умолчанию (`RailTech-backups/<окружение>`)."""

    provider: Literal["gdrive", "yandex"]
    configured: bool
    folder_id: str
    client_email: str
    key_suffix: str | None
    key_updated_at: datetime | None
    login: str
    folder_path: str
    app_password_configured: bool
    app_password_updated_at: datetime | None
    default_folder_path: str
    delivered_at: datetime | None
    last_check: OffsiteCheckOut | None
    secrets_enabled: bool


class OffsiteConnectorIn(BaseModel):
    """Сохранение: `provider` — `yandex` (Яндекс Диск) или `gdrive` (общий диск Google Workspace,
    по умолчанию — как до OPS-YADISK). Google: `key_json` — содержимое JSON-ключа сервисного
    аккаунта
    (`null` — оставить прежний), `folder_id` — ID папки общего диска или её адрес. Яндекс: `login` —
    адрес почты Яндекс 360, `folder_path` — путь папки на Диске (пусто — по умолчанию),
    `app_password` — пароль приложения «Файлы» (`null` — оставить прежний). `password` — пароль
    админа."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["gdrive", "yandex"] = "gdrive"
    key_json: SecretStr | None = Field(default=None, min_length=1, max_length=16384)
    folder_id: str = Field(default="", max_length=512)
    login: str = Field(default="", max_length=254)
    folder_path: str = Field(default="", max_length=255)
    app_password: SecretStr | None = Field(default=None, min_length=1, max_length=256)
    password: SecretStr = Field(min_length=1, max_length=256)
