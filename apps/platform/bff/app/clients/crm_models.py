# Сгенерировано apps/platform/scripts/gen_crm_models.py из packages/contracts/openapi/crm.yaml — не править руками (make -C apps/platform crm-models).

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, RootModel


class Access(StrEnum):
    ok = "ok"
    admin_required = "admin_required"


class Action(StrEnum):
    """
    Главное действие по смыслу
    """

    enter_key = "enter_key"
    enter_token = "enter_token"
    recheck = "recheck"
    reconnect = "reconnect"
    open_settings = "open_settings"
    write_owner = "write_owner"
    write_hosting = "write_hosting"
    disable_provider = "disable_provider"
    open_bus = "open_bus"


class Action1(StrEnum):
    register = "register"
    lead = "lead"
    archive = "archive"


class Action2(StrEnum):
    enter_key = "enter_key"
    enter_token = "enter_token"
    recheck = "recheck"
    reconnect = "reconnect"
    open_settings = "open_settings"
    write_owner = "write_owner"
    write_hosting = "write_hosting"
    disable_provider = "disable_provider"
    open_bus = "open_bus"


class ActionResult(BaseModel):
    id: Annotated[int | None, Field(title="Id")] = None
    ok: Annotated[Literal[True], Field(title="Ok")] = True


class AiBudgetOverrun(BaseModel):
    cost_usd: Annotated[float, Field(title="Cost Usd")]
    daily_usd: Annotated[float, Field(title="Daily Usd")]
    day: Annotated[date, Field(title="Day")]
    system: Annotated[str, Field(title="System")]


class AiSpendReport(BaseModel):
    date_from: Annotated[date, Field(title="Date From")]
    date_to: Annotated[date, Field(title="Date To")]
    erp_connected: Annotated[bool, Field(title="Erp Connected")]
    """
    ERP ходит в шлюз: есть строки `system=erp` за период
    """
    fetched_at: Annotated[AwareDatetime, Field(title="Fetched At")]
    group: Annotated[Group, Field(title="Group")]
    overruns: Annotated[list[AiBudgetOverrun], Field(title="Overruns")]
    rows: Annotated[list[AiSpendRow], Field(title="Rows")]
    systems: Annotated[list[AiSystemBudget], Field(title="Systems")]
    timezone: Annotated[str, Field(title="Timezone")]
    totals: AiSpendTotals
    truncated: Annotated[bool, Field(title="Truncated")]
    """
    Журнал LiteLLM отдал не все строки (потолок выборки)
    """


class AiSpendRow(BaseModel):
    by_system: Annotated[list[AiSpendSystemCost], Field(title="By System")]
    calls: Annotated[int, Field(title="Calls")]
    """
    Строк журнала LiteLLM (вызовов), включая неуспешные
    """
    cost_usd: Annotated[float, Field(title="Cost Usd")]
    failed_calls: Annotated[int, Field(title="Failed Calls")]
    fallback_calls: Annotated[int, Field(title="Fallback Calls")]
    """
    Деградации: успешные вызовы через fallback-model
    """
    input_tokens: Annotated[int, Field(title="Input Tokens")]
    key: Annotated[str, Field(title="Key")]
    """
    День `YYYY-MM-DD`, система, функция или алиас — по `group`
    """
    output_tokens: Annotated[int, Field(title="Output Tokens")]


class AiSpendSystemCost(BaseModel):
    calls: Annotated[int, Field(title="Calls")]
    cost_usd: Annotated[float, Field(title="Cost Usd")]
    system: Annotated[str, Field(title="System")]
    """
    `crm`, `erp` или `other` — вызов без тега системы
    """


class AiSpendTotals(BaseModel):
    calls: Annotated[int, Field(title="Calls")]
    cost_usd: Annotated[float, Field(title="Cost Usd")]
    failed_calls: Annotated[int, Field(title="Failed Calls")]
    fallback_calls: Annotated[int, Field(title="Fallback Calls")]
    input_tokens: Annotated[int, Field(title="Input Tokens")]
    output_tokens: Annotated[int, Field(title="Output Tokens")]


class AiSystemBudget(BaseModel):
    connected: Annotated[bool, Field(title="Connected")]
    """
    За период есть вызовы с тегом этой системы
    """
    daily_usd: Annotated[float, Field(title="Daily Usd")]
    """
    Бюджет на день; 0 — без лимита
    """
    days_over: Annotated[int, Field(title="Days Over")]
    """
    Дней периода с расходом ≥ бюджета
    """
    fallback_calls: Annotated[int, Field(title="Fallback Calls")]
    over_today: Annotated[bool, Field(title="Over Today")]
    period_calls: Annotated[int, Field(title="Period Calls")]
    period_usd: Annotated[float, Field(title="Period Usd")]
    system: Annotated[str, Field(title="System")]
    today_calls: Annotated[int, Field(title="Today Calls")]
    today_usd: Annotated[float, Field(title="Today Usd")]


class AlertReachOut(BaseModel):
    reachable: Annotated[bool, Field(title="Reachable")]
    """
    Оповещение о сбое дойдёт хотя бы до одного адресата
    """
    reason: Annotated[Reason | None, Field(title="Reason")] = None
    """
    Почему не дойдёт: все пути выключены / пути включены, но адресатов нет
    """


class AssistOut(BaseModel):
    """
    Текст для поля ответа (клиенту не отправляется). `notice`: `numbers_removed` — из
    черновика убраны предложения с числами не из базы знаний; `new_numbers` — правка добавила
    числа, возвращён исходный текст.
    """

    cost_usd: Annotated[float | None, Field(title="Cost Usd")] = None
    notice: Annotated[Notice | None, Field(title="Notice")] = None
    text: Annotated[str, Field(title="Text")]


class AvailableChannel(StrEnum):
    email = "email"
    telegram = "telegram"


class BackupDatabase(BaseModel):
    last_success_at: Annotated[AwareDatetime | None, Field(title="Last Success At")]
    """
    Последняя копия базы; нет — None
    """
    name: Annotated[str, Field(title="Name")]


class BackupItem(BaseModel):
    at: Annotated[AwareDatetime, Field(title="At")]
    name: Annotated[str, Field(title="Name")]
    size_bytes: Annotated[int, Field(title="Size Bytes")]


class BackupsOut(BaseModel):
    available: Annotated[bool, Field(title="Available")]
    """
    Том бэкапов смонтирован в api / бакет `backups` читается
    """
    can_request: Annotated[bool, Field(title="Can Request")]
    """
    «Сделать сейчас» доступно (только для тома)
    """
    daemon_alive: Annotated[bool, Field(title="Daemon Alive")]
    """
    Сервис бэкапа отвечает: heartbeat свежее 2 мин
    """
    databases: Annotated[list[BackupDatabase], Field(title="Databases")]
    """
    Последняя копия по каждой базе (бакет)
    """
    error: Annotated[Error | None, Field(title="Error")]
    """
    Почему бакет не прочитан; None — прочитан
    """
    items: Annotated[list[BackupItem], Field(title="Items")]
    last_success_at: Annotated[AwareDatetime | None, Field(title="Last Success At")]
    request_stuck: Annotated[bool, Field(title="Request Stuck")]
    """
    Запрос «Сделать сейчас» старше 2 мин без новой копии — можно повторить
    """
    requested_at: Annotated[AwareDatetime | None, Field(title="Requested At")]
    """
    «Сделать сейчас» ждёт сервис бэкапа
    """
    source: Annotated[Source, Field(title="Source")]
    """
    Откуда статус: том backup-контейнера (dev) или бакет `backups` RustFS (прод)
    """
    stale: Annotated[bool, Field(title="Stale")]
    """
    Последний успешный бэкап старше 26 ч или его нет
    """


class BaseUrlSource(StrEnum):
    db = "db"
    env = "env"
    none = "none"


class BotLinkOut(BaseModel):
    """
    Подписанная ссылка на бота для этого лида (КАН-5, 14 дней).
    """

    url: Annotated[str, Field(title="Url")]


class BotProfileOut(BaseModel):
    profile: BotProfileSettings
    published: ProfilePublishOut | None


class BotProfileSettings(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    description: LocalizedText | None = None
    """
    «Что умеет этот бот?» — видно до /start, до 512 символов
    """
    name: LocalizedText | None = None
    """
    Имя бота в Telegram, до 64 символов
    """
    short_description: LocalizedText | None = None
    """
    Краткое описание в профиле бота и при пересылке, до 120 символов
    """


class CabinetCheckOut(BaseModel):
    """
    Итог `GET <адрес>/health` с сервера CRM: кабинет отвечает `200 healthy`.
    """

    result: Annotated[Result, Field(title="Result")]
    status_code: Annotated[int | None, Field(title="Status Code")] = None
    url: Annotated[str | None, Field(title="Url")]


class CabinetUrlOut(BaseModel):
    """
    Адрес кабинета клиента (D17G-3): действующий адрес и откуда он взят.
    """

    env_url: Annotated[str | None, Field(title="Env Url")]
    """
    Адрес из окружения сервера (значение по умолчанию)
    """
    source: Annotated[Source1, Field(title="Source")]
    """
    `saved` — задан администратором, `env` — из окружения сервера (CABINET_DOMAIN), `none` — нет
    """
    url: Annotated[str | None, Field(title="Url")]
    """
    Действующий адрес; null — не задан ни в настройках, ни в окружении
    """


class CautionEnum(StrEnum):
    """
    `public_domain` — шаблон на публичный почтовый сервис (gmail.com, mail.ru …): правило поймает письма кого угодно
    """

    public_domain = "public_domain"


class Caution(RootModel[CautionEnum | None]):
    root: Annotated[CautionEnum | None, Field(title="Caution")] = None
    """
    `public_domain` — шаблон на публичный почтовый сервис (gmail.com, mail.ru …): правило поймает письма кого угодно
    """


class Channel(StrEnum):
    telegram = "telegram"
    email = "email"
    both = "both"
    none = "none"


class Channel2(StrEnum):
    email = "email"
    telegram = "telegram"


class ChatCandidateOut(BaseModel):
    chat_id: Annotated[int, Field(title="Chat Id")]
    chat_type: Annotated[str, Field(title="Chat Type")]
    detected_at: Annotated[AwareDatetime, Field(title="Detected At")]
    title: Annotated[str, Field(title="Title")]


class ChecklistItem(BaseModel):
    done: Annotated[bool, Field(title="Done")]
    key: Annotated[Key, Field(title="Key")]
    link: Annotated[str, Field(title="Link")]
    unchecked: Annotated[bool | None, Field(title="Unchecked")] = False
    """
    Проверка не выполнялась: шаг не «Готово» и не «Не сделано» — «Не проверено»
    """


class ClientHandoffStatus(StrEnum):
    pending = "pending"
    done = "done"
    failed = "failed"


class CloseOptions(BaseModel):
    """
    Что нужно окну «Закрыть» (LH-1): причины отказа из «Настроек» и решает ли итог ERP.
    """

    lost_reasons: Annotated[list[str], Field(title="Lost Reasons")]
    """
    Устарело: русские подписи `reasons`, остаётся для клиентов прежней версии
    """
    reasons: Annotated[list[CloseReasonOption] | None, Field(title="Reasons")] = None
    """
    Причины отказа: справочник ERP, значения «для лида»
    """
    won_by_erp: Annotated[bool, Field(title="Won By Erp")]


class CloseReasonOption(BaseModel):
    """
    Значение для выбора: код хранится в записи, подпись берётся на языке интерфейса.
    """

    code: Annotated[str, Field(title="Code")]
    name: LocalizedName
    requires_comment: Annotated[bool | None, Field(title="Requires Comment")] = False


class ComponentStatusOut(BaseModel):
    checked_at: Annotated[AwareDatetime | None, Field(title="Checked At")]
    expected_on_stand: Annotated[bool | None, Field(title="Expected On Stand")] = False
    """
    Тестовый стенд: здесь это ожидаемо (секреты сервера, адрес CRM, бот)
    """
    key: Annotated[str, Field(title="Key")]
    reason: Annotated[str, Field(title="Reason")]
    status: Annotated[Status, Field(title="Status")]
    title: Annotated[str, Field(title="Title")]


class ContactDuplicate(BaseModel):
    """
    Другой лид или клиент с тем же номером или почтой — предупреждение, не отказ.
    """

    field: Annotated[FieldModel, Field(title="Field")]
    id: Annotated[int, Field(title="Id")]
    kind: Annotated[Kind, Field(title="Kind")]
    name: Annotated[str, Field(title="Name")]


class ContactsResult(BaseModel):
    duplicates: Annotated[list[ContactDuplicate] | None, Field(title="Duplicates")] = (
        None
    )
    id: Annotated[int | None, Field(title="Id")] = None
    ok: Annotated[Literal[True], Field(title="Ok")] = True


class Created(BaseModel):
    id: Annotated[int, Field(title="Id")]


class DialogAccess(StrEnum):
    """
    Почему сотруднику открыт диалог (поле `access` в `GET /chats`).
    """

    registry = "registry"
    participant = "participant"
    invoiced = "invoiced"


class DialogOut(BaseModel):
    """
    Диалог лида без данных реестра (оценка, квалификация, стадия — в карточке лида).
    """

    access: DialogAccess
    """
    Почему диалог открыт: `registry` — реестр лидов (`leads:read`), `participant` — сотрудник участвует (ответственный за лида, клиента или сделку, автор ответа), `invoiced` — зона «Счета и оплаты» (`chats:invoiced`)
    """
    assigned_user_id: Annotated[int | None, Field(title="Assigned User Id")]
    client_id: Annotated[int | None, Field(title="Client Id")]
    display_name: Annotated[str, Field(title="Display Name")]
    invoiced: Annotated[bool, Field(title="Invoiced")]
    """
    По сделке клиента ERP выставила счёт
    """
    language: Annotated[str, Field(title="Language")]
    last_lead_msg_at: Annotated[AwareDatetime | None, Field(title="Last Lead Msg At")]
    """
    Последнее сообщение клиента
    """
    last_message_at: Annotated[AwareDatetime | None, Field(title="Last Message At")]
    """
    Последнее сообщение в диалоге (клиента, бота или сотрудника)
    """
    lead_id: Annotated[int, Field(title="Lead Id")]
    source: Annotated[str, Field(title="Source")]
    """
    Канал лида: telegram, web, phone, email, referral
    """


class DialogPage(BaseModel):
    items: Annotated[list[DialogOut], Field(title="Items")]
    total: Annotated[int, Field(title="Total")]


class DiscardedKind(StrEnum):
    spam = "spam"
    test = "test"
    duplicate = "duplicate"


class DryRunResponse(BaseModel):
    by_code_candidate: Annotated[dict[str, int], Field(title="By Code Candidate")]
    by_code_current: Annotated[dict[str, int], Field(title="By Code Current")]
    changed: Annotated[list[DryRunRowOut], Field(title="Changed")]
    dialogs: Annotated[int, Field(title="Dialogs")]
    escalated_candidate: Annotated[int, Field(title="Escalated Candidate")]
    escalated_current: Annotated[int, Field(title="Escalated Current")]


class DryRunRowOut(BaseModel):
    at: Annotated[AwareDatetime, Field(title="At")]
    candidate: Annotated[list[str], Field(title="Candidate")]
    current: Annotated[list[str], Field(title="Current")]
    lead_id: Annotated[int, Field(title="Lead Id")]
    run_id: Annotated[int, Field(title="Run Id")]


class EmailBounceOut(BaseModel):
    """
    A delivery report of this letter in the mail log: why it did not arrive.
    """

    at: Annotated[AwareDatetime, Field(title="At")]
    reason: Annotated[Reason1, Field(title="Reason")]
    status: Annotated[str | None, Field(title="Status")] = None


class EmailLogItem(BaseModel):
    """
    Строка журнала доставки; тела письма (временного пароля, ссылок входа) в журнале нет.

    `source` — система-источник: свои письма CRM или запросы ERP и EDS по шине (W18A-P1);
    `purpose` — назначение (код шаблона отправителя), `attachments` — число вложений.
    """

    attachments: Annotated[int, Field(title="Attachments")]
    attempts: Annotated[int, Field(title="Attempts")]
    bounce: EmailBounceOut | None = None
    bounce_address: Annotated[str | None, Field(title="Bounce Address")] = None
    cancelled_at: Annotated[AwareDatetime | None, Field(title="Cancelled At")] = None
    cancelled_by_name: Annotated[str | None, Field(title="Cancelled By Name")] = None
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    error: Annotated[str | None, Field(title="Error")]
    id: Annotated[int, Field(title="Id")]
    lang: Annotated[str, Field(title="Lang")]
    purpose: Annotated[str | None, Field(title="Purpose")]
    refusal_reason: Annotated[RefusalReason | None, Field(title="Refusal Reason")] = (
        None
    )
    requested_by: Annotated[int | None, Field(title="Requested By")]
    sent_at: Annotated[AwareDatetime | None, Field(title="Sent At")]
    source: Annotated[Source2, Field(title="Source")]
    status: Annotated[Status1, Field(title="Status")]
    subject: Annotated[str, Field(title="Subject")]
    template: Annotated[str, Field(title="Template")]
    to_email: Annotated[str, Field(title="To Email")]
    user_id: Annotated[int | None, Field(title="User Id")]


class EmailQueuedOut(BaseModel):
    """
    Письмо поставлено в очередь: номер строки журнала, адрес получателя, статус.
    """

    email_log_id: Annotated[int, Field(title="Email Log Id")]
    status: Annotated[Status1, Field(title="Status")]
    to_email: Annotated[str, Field(title="To Email")]


class EmailUndeliverableOut(BaseModel):
    """
    Mail servers return letters to this address (delivery reports): the card shows «letters do
    not arrive» with the reason in plain words and the date. Absent — nothing known.
    """

    kind: Annotated[Kind1, Field(title="Kind")]
    last_at: Annotated[AwareDatetime, Field(title="Last At")]
    reason: Annotated[Reason1, Field(title="Reason")]
    reports: Annotated[int, Field(title="Reports")]


class ErpCheckOut(BaseModel):
    """
    Итог «Проверить связь»: ответ ERP `GET /api/integration/v1/health` (схема `Health`) и время.

    `rate_limited` — ERP ответила 429 (лимит сервисного токена, шов 0.3.0): это статус, не ошибка;
    `retry_after_s` — через сколько секунд повторить, остальные поля пробы тогда пусты.
    """

    checked_at: Annotated[AwareDatetime, Field(title="Checked At")]
    latency_ms: Annotated[int | None, Field(title="Latency Ms")] = None
    migrations_applied: Annotated[bool | None, Field(title="Migrations Applied")] = None
    queue_alive: Annotated[bool | None, Field(title="Queue Alive")] = None
    retry_after_s: Annotated[int | None, Field(title="Retry After S")] = None
    status: Annotated[Status3, Field(title="Status")]
    version: Annotated[str | None, Field(title="Version")] = None


class ErpPairingOut(BaseModel):
    """
    Итог сопряжения или ротации: состояние коннектора и «Проверить связь», сделанная сразу после.

    Сопряжение удалось, даже если проверка не прошла: тогда `check` пуст, а `check_error` — подкод
    причины (`erp_unauthorized`, `erp_unavailable`, …) для понятной подсказки.
    """

    check: ErpCheckOut | None
    check_error: Annotated[str | None, Field(title="Check Error")]
    status: ErpStatusOut


class ErpStatusOut(BaseModel):
    """
    Коннектор «ERP» (M3-CRM-02): значения секретов не возвращаются — только «задан» и `last4`.
    """

    base_url: Annotated[str, Field(title="Base Url")]
    base_url_source: Annotated[BaseUrlSource, Field(title="Base Url Source")]
    bootstrap_available: Annotated[bool | None, Field(title="Bootstrap Available")] = (
        False
    )
    configured: Annotated[bool, Field(title="Configured")]
    inbound_token_configured: Annotated[
        bool | None, Field(title="Inbound Token Configured")
    ] = False
    inbound_token_last4: Annotated[str | None, Field(title="Inbound Token Last4")] = (
        None
    )
    mode: Annotated[Mode, Field(title="Mode")]
    paired: Annotated[bool | None, Field(title="Paired")] = False
    previous_secret_until: Annotated[
        AwareDatetime | None, Field(title="Previous Secret Until")
    ] = None
    rotation_pending: Annotated[bool | None, Field(title="Rotation Pending")] = False
    secrets_enabled: Annotated[bool, Field(title="Secrets Enabled")]
    suggested_base_url: Annotated[str | None, Field(title="Suggested Base Url")] = (
        "http://erp-backend:8000"
    )
    token_configured: Annotated[bool, Field(title="Token Configured")]
    token_last4: Annotated[str | None, Field(title="Token Last4")]
    token_source: Annotated[TokenSource, Field(title="Token Source")]
    token_updated_at: Annotated[AwareDatetime | None, Field(title="Token Updated At")]
    webhook_secret_configured: Annotated[bool, Field(title="Webhook Secret Configured")]
    webhook_secret_last4: Annotated[str | None, Field(title="Webhook Secret Last4")]
    webhook_secret_previous_configured: Annotated[
        bool, Field(title="Webhook Secret Previous Configured")
    ]
    webhook_secret_previous_last4: Annotated[
        str | None, Field(title="Webhook Secret Previous Last4")
    ]
    webhook_secret_previous_source: Annotated[
        WebhookSecretPreviousSource, Field(title="Webhook Secret Previous Source")
    ]
    webhook_secret_previous_updated_at: Annotated[
        AwareDatetime | None, Field(title="Webhook Secret Previous Updated At")
    ]
    webhook_secret_source: Annotated[
        WebhookSecretSource, Field(title="Webhook Secret Source")
    ]
    webhook_secret_updated_at: Annotated[
        AwareDatetime | None, Field(title="Webhook Secret Updated At")
    ]


class Error(StrEnum):
    """
    Почему бакет не прочитан; None — прочитан
    """

    bucket_missing = "bucket_missing"
    access_denied = "access_denied"
    unreachable = "unreachable"


class Error1(StrEnum):
    rate_limited = "rate_limited"
    telegram_error = "telegram_error"
    bot_not_running = "bot_not_running"


class EscalationOut(BaseModel):
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    handed_by_user_id: Annotated[int | None, Field(title="Handed By User Id")] = None
    handed_by_user_name: Annotated[str | None, Field(title="Handed By User Name")] = (
        None
    )
    id: Annotated[int, Field(title="Id")]
    priority: Annotated[str, Field(title="Priority")]
    reason_codes: Annotated[list[str], Field(title="Reason Codes")]
    reason_text: Annotated[str | None, Field(title="Reason Text")]
    recommendation: Annotated[str | None, Field(title="Recommendation")]
    request_type: Annotated[str | None, Field(title="Request Type")] = None
    sla_due_at: Annotated[AwareDatetime | None, Field(title="Sla Due At")]
    snoozed_until: Annotated[AwareDatetime | None, Field(title="Snoozed Until")]
    status: Annotated[str, Field(title="Status")]
    taken_at: Annotated[AwareDatetime | None, Field(title="Taken At")]
    taken_by_user_id: Annotated[int | None, Field(title="Taken By User Id")]


class ExternalServiceDetailOut(BaseModel):
    checks: Annotated[list[ServiceCheckOut], Field(title="Checks")]
    days: Annotated[list[ServiceDayOut], Field(title="Days")]
    incidents: Annotated[list[IncidentOut], Field(title="Incidents")]
    service: ExternalServiceOut


class ExternalServiceOut(BaseModel):
    action: Annotated[Action | None, Field(title="Action")]
    """
    Главное действие по смыслу
    """
    cause_key: Annotated[str, Field(title="Cause Key")]
    """
    Корень причины; у сервисов с общей причиной он общий
    """
    check: Annotated[str, Field(title="Check")]
    """
    Как проверяется — словами
    """
    checked_at: Annotated[AwareDatetime | None, Field(title="Checked At")]
    checks_24h: Annotated[int, Field(title="Checks 24H")]
    error: Annotated[str | None, Field(title="Error")]
    failures_24h: Annotated[int, Field(title="Failures 24H")]
    fix_path: Annotated[str | None, Field(title="Fix Path")]
    """
    Путь в CRM, где это исправляется
    """
    flaps_24h: Annotated[int, Field(title="Flaps 24H")]
    """
    Провалов (полос сбоя) за сутки: «Нестабильно», когда их много
    """
    frequency: Annotated[Frequency, Field(title="Frequency")]
    hint: Annotated[str | None, Field(title="Hint")]
    """
    Что сделать, если не в норме
    """
    incident: IncidentOut | None
    key: Annotated[str, Field(title="Key")]
    last_recovered_at: Annotated[AwareDatetime | None, Field(title="Last Recovered At")]
    """
    Когда восстановился после последнего сбоя за 30 дней (журнал инцидентов)
    """
    latency_ms: Annotated[int | None, Field(title="Latency Ms")]
    metrics: Annotated[dict[str, float | int | str | None], Field(title="Metrics")]
    more_actions: Annotated[list[MoreAction], Field(title="More Actions")]
    """
    Запасные действия
    """
    owner: Annotated[Owner | None, Field(title="Owner")]
    """
    Кто исправляет; нет — исправлять нечего
    """
    p95_ms_24h: Annotated[int | None, Field(title="P95 Ms 24H")]
    purpose: Annotated[str, Field(title="Purpose")]
    since: Annotated[AwareDatetime | None, Field(title="Since")]
    """
    Когда впервые обнаружено (не в порядке с …)
    """
    source: Annotated[Source3, Field(title="Source")]
    """
    Кто проверяет: CRM сама или передаёт ERP
    """
    stale: Annotated[bool, Field(title="Stale")]
    state: Annotated[State, Field(title="State")]
    """
    Состояние словом: сломано, работает с перебоями, не настроено, выключено намеренно, ожидаемо на стенде, не проверено, работает
    """
    status: Annotated[Status4, Field(title="Status")]
    summary: Annotated[str, Field(title="Summary")]
    switch: ServiceSwitchOut | None
    system: Annotated[System, Field(title="System")]
    title: Annotated[str, Field(title="Title")]
    uptime_24h: Annotated[float | None, Field(title="Uptime 24H")]
    uptime_7d: Annotated[float | None, Field(title="Uptime 7D")]


class ExternalServicesOut(BaseModel):
    alerts: AlertReachOut | None = None
    """
    Дойдут ли оповещения о сбоях до адресатов (по настройкам, без отправки)
    """
    checked_at: Annotated[AwareDatetime | None, Field(title="Checked At")]
    groups: Annotated[list[ServiceGroupOut], Field(title="Groups")]
    """
    Не-`ok` сервисы, свёрнутые по причине
    """
    services: Annotated[list[ExternalServiceOut], Field(title="Services")]
    stand: Annotated[bool, Field(title="Stand")]
    """
    Тестовый стенд (не прод): часть причин «ожидаема»
    """
    summary: ExternalServicesSummary


class ExternalServicesSummary(BaseModel):
    disabled: Annotated[int, Field(title="Disabled")]
    fail: Annotated[int, Field(title="Fail")]
    off: Annotated[int, Field(title="Off")]
    ok: Annotated[int, Field(title="Ok")]
    unknown: Annotated[int, Field(title="Unknown")]
    warn: Annotated[int, Field(title="Warn")]


class FieldModel(StrEnum):
    phone = "phone"
    email = "email"


class Frequency(StrEnum):
    minute = "minute"
    quarter = "quarter"
    erp = "erp"


class Group(StrEnum):
    day = "day"
    system = "system"
    feature = "feature"
    model = "model"


class HandedLeadList(BaseModel):
    items: Annotated[list[HandedLeadOut], Field(title="Items")]


class HandedLeadOut(BaseModel):
    """
    A lead handed to the partner (history of the company card in the Platform).
    """

    comment: Annotated[str | None, Field(title="Comment")] = None
    handed_at: Annotated[AwareDatetime, Field(title="Handed At")]
    lead_id: Annotated[int, Field(title="Lead Id")]
    name: Annotated[str, Field(title="Name")]


class HandedPartnerOut(BaseModel):
    """
    Who the lead was handed to (LEAD-CLOSE-2): ERP company id, its name at closing, the note.
    """

    comment: Annotated[str | None, Field(title="Comment")] = None
    company_id: Annotated[int, Field(title="Company Id")]
    name: Annotated[str, Field(title="Name")]


class HandoffFacts(BaseModel):
    """
    Факты квалификации от бота (коды CRM: срок `<1m|<3m|<12m|>12m`, роль `decision_maker|…`).
    """

    budget_hint: Annotated[str | None, Field(title="Budget Hint")] = None
    company: Annotated[str | None, Field(title="Company")] = None
    company_size: Annotated[str | None, Field(title="Company Size")] = None
    decision_role: Annotated[str | None, Field(title="Decision Role")] = None
    interest: Annotated[list[str] | None, Field(title="Interest")] = None
    region: Annotated[str | None, Field(title="Region")] = None
    timeline: Annotated[str | None, Field(title="Timeline")] = None


class HandoffNote(BaseModel):
    """
    Записка передачи (CRM-06, D1-1): запрос, факты, причина, рекомендуемый шаг — как в
    карточке канала команды, без сырых кодов продуктов. Причины — коды `reason_codes`
    (подписи — у экрана).
    """

    facts: HandoffFacts | None = None
    last_lead_message: Annotated[str | None, Field(title="Last Lead Message")] = None
    reason_codes: Annotated[list[str] | None, Field(title="Reason Codes")] = None
    reason_text: Annotated[str | None, Field(title="Reason Text")] = None
    recommendation: Annotated[str | None, Field(title="Recommendation")] = None
    request: Annotated[str | None, Field(title="Request")] = None


class Health(StrEnum):
    """
    Состояние приёма — то же правило и порог `imap_warn_after_minutes`, что у карточки службы «Почта: приём» в состоянии системы: `off` не подключён, `ok` работает (в том числе сбой сети в пределах порога), `warn` опрос давно не шёл, `fail` ящик не открывается
    """

    off = "off"
    ok = "ok"
    warn = "warn"
    fail = "fail"


class Health1(StrEnum):
    ok = "ok"
    problem = "problem"
    unknown = "unknown"


class ImapCheckOut(BaseModel):
    """
    «Проверить приём»: ок или причина словом-кодом (без исключения — без нового `Reason`).
    """

    detail: Annotated[str | None, Field(title="Detail")] = None
    error_kind: Annotated[str | None, Field(title="Error Kind")] = None
    latency_ms: Annotated[int | None, Field(title="Latency Ms")] = None
    messages: Annotated[int | None, Field(title="Messages")] = None
    ok: Annotated[bool, Field(title="Ok")]


class ImapFolderOut(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    label: Annotated[str, Field(title="Label")]
    """
    Имя для человека (modified UTF-7 раскодирован)
    """
    name: Annotated[str, Field(max_length=200, min_length=1, title="Name")]
    spam: Annotated[bool | None, Field(title="Spam")] = False


class ImapFoldersOut(BaseModel):
    """
    «Найти папки»: список папок ящика (`LIST`) или причина словом-кодом.
    """

    detail: Annotated[str | None, Field(title="Detail")] = None
    error_kind: Annotated[str | None, Field(title="Error Kind")] = None
    folders: Annotated[list[ImapServerFolder] | None, Field(title="Folders")] = None
    ok: Annotated[bool, Field(title="Ok")]
    spam_suggestion: Annotated[str | None, Field(title="Spam Suggestion")] = None
    """
    Спам-папка по флагу \\Junk или единственному привычному имени
    """


class ImapHistoryOut(BaseModel):
    """
    Загрузка писем за период: ход и итог. `found` — сколько берём (не больше 2000), `limited` —
    в периоде писем больше, взяты новые.
    """

    created: Annotated[int, Field(title="Created")]
    days: Annotated[int, Field(title="Days")]
    error_kind: Annotated[str | None, Field(title="Error Kind")]
    finished_at: Annotated[AwareDatetime | None, Field(title="Finished At")]
    found: Annotated[int, Field(title="Found")]
    id: Annotated[int, Field(title="Id")]
    limited: Annotated[bool, Field(title="Limited")]
    processed: Annotated[int, Field(title="Processed")]
    started_at: Annotated[AwareDatetime, Field(title="Started At")]
    status: Annotated[Status5, Field(title="Status")]


class ImapServerFolder(BaseModel):
    junk: Annotated[bool, Field(title="Junk")]
    """
    Сервер отметил папку флагом \\Junk (RFC 6154)
    """
    label: Annotated[str, Field(title="Label")]
    name: Annotated[str, Field(title="Name")]
    selectable: Annotated[bool, Field(title="Selectable")]


class ImapStatusOut(BaseModel):
    """
    Приём почты: несекретное и состояние секретов (только на запись).
    """

    assist_enabled: Annotated[bool, Field(title="Assist Enabled")]
    configured: Annotated[bool, Field(title="Configured")]
    folders: Annotated[list[ImapFolderOut] | None, Field(title="Folders")] = None
    """
    Папки опроса; по умолчанию одна — `mailbox`
    """
    health: Annotated[Health, Field(title="Health")]
    """
    Состояние приёма — то же правило и порог `imap_warn_after_minutes`, что у карточки службы «Почта: приём» в состоянии системы: `off` не подключён, `ok` работает (в том числе сбой сети в пределах порога), `warn` опрос давно не шёл, `fail` ящик не открывается
    """
    history: ImapHistoryOut | None = None
    """
    Последняя загрузка писем за период
    """
    host: Annotated[str, Field(title="Host")]
    last_error: Annotated[str | None, Field(title="Last Error")]
    last_error_kind: Annotated[str | None, Field(title="Last Error Kind")]
    last_ok_at: Annotated[AwareDatetime | None, Field(title="Last Ok At")]
    last_poll_at: Annotated[AwareDatetime | None, Field(title="Last Poll At")]
    mailbox: Annotated[str, Field(title="Mailbox")]
    password_configured: Annotated[bool, Field(title="Password Configured")]
    password_last4: Annotated[str | None, Field(title="Password Last4")]
    password_updated_at: Annotated[
        AwareDatetime | None, Field(title="Password Updated At")
    ]
    personal_label: Annotated[str | None, Field(title="Personal Label")] = (
        "Адресовано лично"
    )
    """
    Пометка у такого письма
    """
    personal_rule: Annotated[bool | None, Field(title="Personal Rule")] = True
    """
    «Адресовано лично»: сотрудник в «Кому», ящик в копии — письмо ему
    """
    port: Annotated[int, Field(title="Port")]
    secrets_enabled: Annotated[bool, Field(title="Secrets Enabled")]
    security: Annotated[Security, Field(title="Security")]
    trusted_auth_effective: Annotated[
        list[str] | None, Field(title="Trusted Auth Effective")
    ] = None
    """
    Кому верим на самом деле: заданный список или серверы провайдера нашего ящика по хосту IMAP; пусто — никому (хост не из известных провайдеров)
    """
    trusted_auth_servers: Annotated[
        list[str] | None, Field(title="Trusted Auth Servers")
    ] = None
    """
    Доверенные `authserv-id` почтовых серверов (домен с поддоменами): только их `Authentication-Results` подтверждает отправителя для правил «отправитель → тип»; пусто — выводится из хоста IMAP (см. `trusted_auth_effective`)
    """
    username: Annotated[str, Field(title="Username")]


class InboundMailAddress(BaseModel):
    """
    Адрес письма: сотрудник CRM по адресу и/или сам общий ящик.
    """

    email: Annotated[str, Field(title="Email")]
    mailbox: Annotated[bool | None, Field(title="Mailbox")] = False
    staff: InboundMailPerson | None = None


class InboundMailAssist(BaseModel):
    """
    Подсказка помощника (по кнопке «Подсказать»): суть письма и тип. Ничего сама не делает;
    `none`
    — не
    запрашивали, `off` — помощник выключен админом. Тип письма — `InboundMailItem.type` (справочник
    «Типы входящих писем»); `kind` и `action` — устаревшие поля до MAIL-TYPES, у новых подсказок
    `null`.
    """

    action: Annotated[Action1 | None, Field(title="Action")] = None
    kind: Annotated[Kind2 | None, Field(title="Kind")] = None
    status: Annotated[Status6, Field(title="Status")]
    summary: Annotated[str | None, Field(title="Summary")] = None


class InboundMailAttachment(BaseModel):
    content_type: Annotated[str, Field(title="Content Type")]
    index: Annotated[int, Field(title="Index")]
    inline: Annotated[bool | None, Field(title="Inline")] = False
    """
    Картинка встроена в письмо — в списке вложений не показывается
    """
    name: Annotated[str, Field(title="Name")]
    size: Annotated[int, Field(title="Size")]


class InboundMailBulkArchiveOut(BaseModel):
    archived: Annotated[list[int], Field(title="Archived")]
    skipped: Annotated[list[InboundMailSkippedItem], Field(title="Skipped")]


class InboundMailCheckOut(BaseModel):
    """
    Итог «Проверить почту»: `ok` — ящик прочитан (`created` — сколько новых писем), `off` — приём
    не настроен, `error` — не удалось (`error_kind` — вид без деталей сервера), `checking` —
    проверка уже идёт или продолжается в фоне: письма появятся в списке сами.
    """

    checked_at: Annotated[AwareDatetime | None, Field(title="Checked At")] = None
    """
    Когда проверка закончилась; у `checking` — пусто
    """
    created: Annotated[int | None, Field(ge=0, title="Created")] = 0
    """
    Новых писем в очереди после проверки
    """
    error_kind: Annotated[str | None, Field(title="Error Kind")] = None
    """
    Вид ошибки: auth_failed, unavailable, tls_failed, invalid_host, mailbox_missing, internal
    """
    status: Annotated[Status7, Field(title="Status")]


class InboundMailCounts(BaseModel):
    """
    Числа вкладок в рамках прав сотрудника: новые (из них «из истории»), мои в работе, все в
    работе, разобранные, подозрительные, все.
    """

    all: Annotated[int, Field(title="All")]
    done: Annotated[int, Field(title="Done")]
    history: Annotated[int, Field(title="History")]
    in_work: Annotated[int, Field(title="In Work")]
    mine: Annotated[int, Field(title="Mine")]
    new: Annotated[int, Field(title="New")]
    spam: Annotated[int, Field(title="Spam")]
    unread_new: Annotated[int, Field(title="Unread New")]
    """
    Новых, которые этот сотрудник ещё не открывал
    """


class InboundMailEvent(BaseModel):
    """
    Строка журнала письма: действие кодом (подпись — на стороне интерфейса).
    """

    action: Annotated[str, Field(title="Action")]
    actor: InboundMailPerson | None = None
    at: Annotated[AwareDatetime, Field(title="At")]
    detail: Annotated[str | None, Field(title="Detail")] = None


class InboundMailHandoverTarget(BaseModel):
    id: Annotated[int, Field(title="Id")]
    name: Annotated[str, Field(title="Name")]


class InboundMailHandoverTargets(BaseModel):
    items: Annotated[list[InboundMailHandoverTarget], Field(title="Items")]


class InboundMailItem(BaseModel):
    activity_at: Annotated[AwareDatetime, Field(title="Activity At")]
    """
    Время последнего входящего письма записи
    """
    assigned_at: Annotated[AwareDatetime | None, Field(title="Assigned At")] = None
    assignee: InboundMailPerson | None = None
    """
    «В работе у …»; у `new` с `thread_reply` — прежний исполнитель, справкой
    """
    assist: InboundMailAssist
    attachments_count: Annotated[int, Field(title="Attachments Count")]
    client: InboundMailLink | None = None
    eds_waiting: Annotated[bool | None, Field(title="Eds Waiting")] = False
    """
    Регистрация начата, событие о ВХ не пришло в срок
    """
    from_email: Annotated[str, Field(title="From Email")]
    from_history: Annotated[bool | None, Field(title="From History")] = False
    """
    Загружено «за период» и старше 3 дней: в списке, не строкой «Моих задач»
    """
    from_name: Annotated[str, Field(title="From Name")]
    id: Annotated[int, Field(title="Id")]
    lead: InboundMailLink | None = None
    """
    Открытый лид с этим адресом (связка) или лид-итог
    """
    lead_joined: Annotated[bool | None, Field(title="Lead Joined")] = False
    """
    Письмо уже присоединено к лиду (`lead` — именно он): «Ответить» ведёт в переписку лида, «Создать лид» письма из лида не уводит
    """
    messages_count: Annotated[int | None, Field(title="Messages Count")] = 1
    """
    Входящих писем в записи (цепочка)
    """
    personal: Annotated[bool | None, Field(title="Personal")] = False
    """
    Адресовано лично сотруднику (правило ящика)
    """
    preview: Annotated[str, Field(title="Preview")]
    """
    Начало текста письма (до 200 символов)
    """
    received_at: Annotated[AwareDatetime, Field(title="Received At")]
    result: InboundMailResult | None = None
    """
    Итог у `done`
    """
    sender_check: Annotated[SenderCheck | None, Field(title="Sender Check")] = None
    """
    Правило «отправитель → тип» не применено: `unverified` — отправитель не подтверждён (SPF/DKIM/DMARC не прошли), `unknown` — проверить нельзя (нет заголовка `Authentication-Results`)
    """
    sent_at: Annotated[AwareDatetime | None, Field(title="Sent At")]
    status: Annotated[Status8, Field(title="Status")]
    subject: Annotated[str, Field(title="Subject")]
    thread_reply: Annotated[bool | None, Field(title="Thread Reply")] = False
    """
    «Новое (ответ в цепочке)»: клиент ответил на разобранное
    """
    type: InboundMailType | None = None
    """
    Тип письма из справочника; `null` — не определён
    """
    unread: Annotated[bool | None, Field(title="Unread")] = False
    """
    Не прочитано этим сотрудником
    """


class InboundMailLeadOut(BaseModel):
    created: Annotated[bool, Field(title="Created")]
    """
    false — письмо добавлено заметкой в открытый лид с этим адресом
    """
    lead_id: Annotated[int, Field(title="Lead Id")]


class InboundMailLink(BaseModel):
    id: Annotated[int, Field(title="Id")]
    name: Annotated[str, Field(title="Name")]


class InboundMailMessage(BaseModel):
    """
    Входящее письмо записи (первое — корень); вложения качаются по `id` письма.
    """

    at: Annotated[AwareDatetime, Field(title="At")]
    attachments: Annotated[list[InboundMailAttachment], Field(title="Attachments")]
    from_email: Annotated[str, Field(title="From Email")]
    from_name: Annotated[str, Field(title="From Name")]
    html: Annotated[str | None, Field(title="Html")] = None
    """
    Безопасная HTML-версия (санитизация на сервере; показывать только в iframe с sandbox без скриптов и строгим CSP); внешние картинки без src — адрес в data-rt-src; нет — письмо без HTML или слишком большое
    """
    html_remote_images: Annotated[int | None, Field(title="Html Remote Images")] = 0
    """
    Сколько внешних картинок ждут кнопки «Показать»
    """
    id: Annotated[int, Field(title="Id")]
    new_participant: Annotated[bool | None, Field(title="New Participant")] = False
    """
    Письмо от адреса, которого в цепочке не было («новый участник переписки»)
    """
    text: Annotated[str, Field(title="Text")]
    """
    Текст без цитаты и подписи, нормализованный
    """
    text_tail: Annotated[str | None, Field(title="Text Tail")] = ""
    """
    Цитата прошлой переписки и подпись — свёрнуты под «…»
    """


class InboundMailOut(BaseModel):
    activity_at: Annotated[AwareDatetime, Field(title="Activity At")]
    """
    Время последнего входящего письма записи
    """
    assigned_at: Annotated[AwareDatetime | None, Field(title="Assigned At")] = None
    assignee: InboundMailPerson | None = None
    """
    «В работе у …»; у `new` с `thread_reply` — прежний исполнитель, справкой
    """
    assist: InboundMailAssist
    attachments: Annotated[list[InboundMailAttachment], Field(title="Attachments")]
    attachments_count: Annotated[int, Field(title="Attachments Count")]
    cc: Annotated[list[InboundMailAddress], Field(title="Cc")]
    client: InboundMailLink | None = None
    eds_letter_id: Annotated[str | None, Field(title="Eds Letter Id")]
    eds_waiting: Annotated[bool | None, Field(title="Eds Waiting")] = False
    """
    Регистрация начата, событие о ВХ не пришло в срок
    """
    from_email: Annotated[str, Field(title="From Email")]
    from_history: Annotated[bool | None, Field(title="From History")] = False
    """
    Загружено «за период» и старше 3 дней: в списке, не строкой «Моих задач»
    """
    from_name: Annotated[str, Field(title="From Name")]
    id: Annotated[int, Field(title="Id")]
    import_id: Annotated[UUID | None, Field(title="Import Id")] = None
    """
    Письмо передано в единый импорт (кнопка «Импорт», ИМП-4)
    """
    import_number: Annotated[str | None, Field(title="Import Number")] = None
    """
    Номер импорта в реестре EDS; пусто, пока реестр не ответил
    """
    inns: Annotated[list[str], Field(title="Inns")]
    journal: Annotated[list[InboundMailEvent], Field(title="Journal")]
    lead: InboundMailLink | None = None
    """
    Открытый лид с этим адресом (связка) или лид-итог
    """
    lead_joined: Annotated[bool | None, Field(title="Lead Joined")] = False
    """
    Письмо уже присоединено к лиду (`lead` — именно он): «Ответить» ведёт в переписку лида, «Создать лид» письма из лида не уводит
    """
    messages: Annotated[list[InboundMailMessage], Field(title="Messages")]
    """
    Все входящие письма записи по времени, корень первым
    """
    messages_count: Annotated[int | None, Field(title="Messages Count")] = 1
    """
    Входящих писем в записи (цепочка)
    """
    personal: Annotated[bool | None, Field(title="Personal")] = False
    """
    Адресовано лично сотруднику (правило ящика)
    """
    personal_label: Annotated[str, Field(title="Personal Label")]
    """
    Пометка «адресовано лично» из настроек
    """
    preview: Annotated[str, Field(title="Preview")]
    """
    Начало текста письма (до 200 символов)
    """
    received_at: Annotated[AwareDatetime, Field(title="Received At")]
    replies: Annotated[list[InboundMailReply], Field(title="Replies")]
    """
    Наши ответы из журнала почты
    """
    reply_all_copy: Annotated[list[str], Field(title="Reply All Copy")]
    """
    Кому уйдёт копия при «Ответить всем» (без общего ящика и отправителя)
    """
    reply_options: Annotated[list[str], Field(title="Reply Options")]
    """
    Кому можно ответить: адреса цепочки (кроме общего ящика)
    """
    reply_to: Annotated[str, Field(title="Reply To")]
    """
    Кому ответ по умолчанию: отправитель корня цепочки
    """
    result: InboundMailResult | None = None
    """
    Итог у `done`
    """
    sender_check: Annotated[SenderCheck | None, Field(title="Sender Check")] = None
    """
    Правило «отправитель → тип» не применено: `unverified` — отправитель не подтверждён (SPF/DKIM/DMARC не прошли), `unknown` — проверить нельзя (нет заголовка `Authentication-Results`)
    """
    sent_at: Annotated[AwareDatetime | None, Field(title="Sent At")]
    skipped: Annotated[list[InboundMailSkipped], Field(title="Skipped")]
    status: Annotated[Status8, Field(title="Status")]
    subject: Annotated[str, Field(title="Subject")]
    text: Annotated[str, Field(title="Text")]
    thread_reply: Annotated[bool | None, Field(title="Thread Reply")] = False
    """
    «Новое (ответ в цепочке)»: клиент ответил на разобранное
    """
    to: Annotated[list[InboundMailAddress], Field(title="To")]
    too_large: Annotated[bool, Field(title="Too Large")]
    type: InboundMailType | None = None
    """
    Тип письма из справочника; `null` — не определён
    """
    unread: Annotated[bool | None, Field(title="Unread")] = False
    """
    Не прочитано этим сотрудником
    """


class InboundMailPage(BaseModel):
    counts: InboundMailCounts
    items: Annotated[list[InboundMailItem], Field(title="Items")]
    mailbox: InboundMailbox
    total: Annotated[int, Field(title="Total")]


class InboundMailPerson(BaseModel):
    id: Annotated[int, Field(title="Id")]
    name: Annotated[str, Field(title="Name")]


class InboundMailReply(BaseModel):
    by: InboundMailPerson | None = None
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    id: Annotated[int, Field(title="Id")]
    sent_at: Annotated[AwareDatetime | None, Field(title="Sent At")]
    status: Annotated[str, Field(title="Status")]
    subject: Annotated[str, Field(title="Subject")]
    to_email: Annotated[str, Field(title="To Email")]


class InboundMailResult(BaseModel):
    """
    Итог «Разобрано»: что сделано, кто и когда; ВХ и лид — для ссылки из списка.
    """

    at: Annotated[AwareDatetime | None, Field(title="At")] = None
    by: InboundMailPerson | None = None
    lead: InboundMailLink | None = None
    letter_number: Annotated[str | None, Field(title="Letter Number")] = None
    outcome: Annotated[Outcome | None, Field(title="Outcome")]
    """
    registered — ВХ, lead — лид или заметка, replied — ответ отправлен, archived — в архив с причиной, price — прайс или КП поставщика загружен, handled — переданное письмо обработал исполнитель; `null` у писем, разобранных до W18A-P2-3
    """
    reason: Annotated[str | None, Field(title="Reason")] = None
    """
    Причина архива
    """


class InboundMailSkipped(BaseModel):
    name: Annotated[str, Field(title="Name")]
    reason: Annotated[str, Field(title="Reason")]
    """
    type — тип не из белого списка, size — больше 25 МБ, count — больше 20
    """


class InboundMailSkippedItem(BaseModel):
    assignee: InboundMailPerson | None = None
    id: Annotated[int, Field(title="Id")]
    reason: Annotated[Reason3, Field(title="Reason")]


class InboundMailType(BaseModel):
    """
    Тип письма в списке и карточке: название, тег и действие по умолчанию (основная кнопка
    карточки).
    """

    active: Annotated[bool, Field(title="Active")]
    """
    Тип отключён: у письма остаётся, предлагать его больше не будем
    """
    code: Annotated[str, Field(title="Code")]
    color: Annotated[str, Field(title="Color")]
    default_action: Annotated[str, Field(title="Default Action")]
    icon: Annotated[str, Field(title="Icon")]
    letter_kind: Annotated[str | None, Field(title="Letter Kind")] = None
    """
    Вид документа EDS (код): им форма ВХ из письма этого типа предзаполняется
    """
    name: LocalizedName
    source: Annotated[Source4, Field(title="Source")]
    """
    Кто выбрал: правило отправителя, помощник (человек подтверждает) или человек
    """


class InboundMailbox(BaseModel):
    """
    Состояние приёма для подсказки в очереди и строки здоровья.
    """

    configured: Annotated[bool, Field(title="Configured")]
    last_error_kind: Annotated[str | None, Field(title="Last Error Kind")] = None
    last_ok_at: Annotated[AwareDatetime | None, Field(title="Last Ok At")] = None
    last_poll_at: Annotated[AwareDatetime | None, Field(title="Last Poll At")] = None
    personal_label: Annotated[str | None, Field(title="Personal Label")] = (
        "Адресовано лично"
    )
    """
    Пометка письма «адресовано лично» (настройка)
    """


class InboxResponse(BaseModel):
    escalations: Annotated[list[LeadOut], Field(title="Escalations")]
    mine: Annotated[list[LeadOut], Field(title="Mine")]
    unassigned: Annotated[list[LeadOut], Field(title="Unassigned")]


class IncidentOut(BaseModel):
    alerted: Annotated[bool, Field(title="Alerted")]
    duration_s: Annotated[int | None, Field(title="Duration S")]
    """
    Длительность закрытого инцидента, секунд
    """
    ended_at: Annotated[AwareDatetime | None, Field(title="Ended At")]
    id: Annotated[int, Field(title="Id")]
    last_error: Annotated[str | None, Field(title="Last Error")]
    recovery_alerted: Annotated[bool, Field(title="Recovery Alerted")]
    started_at: Annotated[AwareDatetime, Field(title="Started At")]
    summary: Annotated[str, Field(title="Summary")]


class InvitationOut(BaseModel):
    """
    Приглашение клиента в кабинет: последняя попытка и что можно сделать дальше.
    """

    available_channels: Annotated[
        list[AvailableChannel] | None, Field(title="Available Channels")
    ] = None
    can_resend: Annotated[bool | None, Field(title="Can Resend")] = False
    can_revoke: Annotated[bool | None, Field(title="Can Revoke")] = False
    channel: Annotated[Channel, Field(title="Channel")]
    contact_id: Annotated[int | None, Field(title="Contact Id")] = None
    contact_name: Annotated[str | None, Field(title="Contact Name")] = None
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    error: Annotated[str | None, Field(title="Error")] = None
    error_text: Annotated[str | None, Field(title="Error Text")] = None
    id: Annotated[int, Field(title="Id")]
    revoked_at: Annotated[AwareDatetime | None, Field(title="Revoked At")] = None
    sent_at: Annotated[AwareDatetime | None, Field(title="Sent At")] = None
    sent_via: Annotated[list[SentViaEnum] | None, Field(title="Sent Via")] = None
    status: Annotated[Status10, Field(title="Status")]
    suggested_channel: Annotated[
        SuggestedChannel | None, Field(title="Suggested Channel")
    ] = None


class KbChunkOut(BaseModel):
    content: Annotated[str, Field(title="Content")]
    heading_path: Annotated[str | None, Field(title="Heading Path")]
    id: Annotated[int, Field(title="Id")]
    position: Annotated[int, Field(title="Position")]
    token_count: Annotated[int, Field(title="Token Count")]


class KbDocumentOut(BaseModel):
    chunk_count: Annotated[int, Field(title="Chunk Count")]
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    id: Annotated[int, Field(title="Id")]
    ingest_error: Annotated[str | None, Field(title="Ingest Error")]
    ingest_status: Annotated[str, Field(title="Ingest Status")]
    is_active: Annotated[bool, Field(title="Is Active")]
    language: Annotated[str, Field(title="Language")]
    mime: Annotated[str | None, Field(title="Mime")]
    product_key: Annotated[str | None, Field(title="Product Key")]
    source_type: Annotated[str, Field(title="Source Type")]
    title: Annotated[str, Field(title="Title")]
    updated_at: Annotated[AwareDatetime, Field(title="Updated At")]
    version: Annotated[int, Field(title="Version")]


class KbGapOut(BaseModel):
    best_score: Annotated[float | None, Field(title="Best Score")]
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    id: Annotated[int, Field(title="Id")]
    language: Annotated[str, Field(title="Language")]
    lead_id: Annotated[int | None, Field(title="Lead Id")]
    occurrences: Annotated[int, Field(title="Occurrences")]
    question: Annotated[str, Field(title="Question")]
    resolved_document_id: Annotated[int | None, Field(title="Resolved Document Id")]
    status: Annotated[str, Field(title="Status")]
    updated_at: Annotated[AwareDatetime, Field(title="Updated At")]


class KbGapPage(BaseModel):
    items: Annotated[list[KbGapOut], Field(title="Items")]
    total: Annotated[int, Field(title="Total")]


class Key(StrEnum):
    company = "company"
    business_hours = "business_hours"
    models = "models"
    bot = "bot"
    channel = "channel"
    kb = "kb"
    team = "team"
    test_dialog = "test_dialog"
    erp = "erp"
    mail = "mail"
    first_employee = "first_employee"


class KeySource(StrEnum):
    crm = "crm"
    env = "env"


class Kind(StrEnum):
    lead = "lead"
    client = "client"


class Kind1(StrEnum):
    permanent = "permanent"
    soft = "soft"


class Kind2(StrEnum):
    buyer = "buyer"
    official = "official"
    supplier_doc = "supplier_doc"
    other = "other"


class Kind3(StrEnum):
    deal = "deal"
    quote = "quote"
    invoice = "invoice"
    act = "act"


class Kind4(StrEnum):
    vendor = "vendor"
    langfuse = "langfuse"
    mail = "mail"
    telegram = "telegram"
    erp = "erp"


class Language(StrEnum):
    ru = "ru"
    uz = "uz"
    en = "en"


class LeadDetail(BaseModel):
    assigned_user_id: Annotated[int | None, Field(title="Assigned User Id")]
    assigned_user_name: Annotated[str | None, Field(title="Assigned User Name")] = None
    backoffice_mode: Annotated[str | None, Field(title="Backoffice Mode")] = "local"
    can_create_request: Annotated[bool | None, Field(title="Can Create Request")] = (
        False
    )
    can_hand_over: Annotated[bool | None, Field(title="Can Hand Over")] = False
    can_return_to_bot: Annotated[bool | None, Field(title="Can Return To Bot")] = None
    can_take: Annotated[bool | None, Field(title="Can Take")] = False
    client_contact_id: Annotated[int | None, Field(title="Client Contact Id")] = None
    client_handoff_error: Annotated[str | None, Field(title="Client Handoff Error")] = (
        None
    )
    client_handoff_status: Annotated[
        ClientHandoffStatus | None, Field(title="Client Handoff Status")
    ] = None
    client_id: Annotated[int | None, Field(title="Client Id")] = None
    client_in_erp: Annotated[bool | None, Field(title="Client In Erp")] = False
    client_phone_e164: Annotated[str | None, Field(title="Client Phone E164")] = None
    company_name: Annotated[str | None, Field(title="Company Name")] = None
    confirmation: NoticeOut | None = None
    consent_given_at: Annotated[AwareDatetime | None, Field(title="Consent Given At")]
    consent_method: Annotated[str | None, Field(title="Consent Method")] = None
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    discarded_kind: Annotated[DiscardedKind | None, Field(title="Discarded Kind")] = (
        None
    )
    display_name: Annotated[str, Field(title="Display Name")]
    duplicate_of_lead_id: Annotated[int | None, Field(title="Duplicate Of Lead Id")] = (
        None
    )
    email: Annotated[str | None, Field(title="Email")] = None
    email_undeliverable: EmailUndeliverableOut | None = None
    erp_company_id: Annotated[int | None, Field(title="Erp Company Id")] = None
    erp_deal_id: Annotated[int | None, Field(title="Erp Deal Id")] = None
    escalation: EscalationOut | None = None
    first_response_due_at: Annotated[
        AwareDatetime | None, Field(title="First Response Due At")
    ] = None
    first_response_overdue: Annotated[
        bool | None, Field(title="First Response Overdue")
    ] = False
    handed_to_partner: HandedPartnerOut | None = None
    handoff_note: HandoffNote | None = None
    has_email: Annotated[bool | None, Field(title="Has Email")] = False
    has_phone: Annotated[bool | None, Field(title="Has Phone")] = False
    has_telegram: Annotated[bool | None, Field(title="Has Telegram")] = False
    id: Annotated[int, Field(title="Id")]
    invitation: InvitationOut | None = None
    is_test: Annotated[bool | None, Field(title="Is Test")] = False
    language: Annotated[str, Field(title="Language")]
    last_lead_msg_at: Annotated[AwareDatetime | None, Field(title="Last Lead Msg At")]
    letter: LeadLetterOut | None = None
    lost_reason: Annotated[str | None, Field(title="Lost Reason")] = None
    lost_reason_code: Annotated[str | None, Field(title="Lost Reason Code")] = None
    lost_reason_names: LocalizedName | None = None
    messenger_holder: MessengerHolder | None = None
    my_access: LeadMyAccess | None = None
    need_summary: Annotated[str | None, Field(title="Need Summary")]
    notes_count: Annotated[int, Field(title="Notes Count")]
    open_service_request_id: Annotated[
        int | None, Field(title="Open Service Request Id")
    ] = None
    origin: LeadOriginOut | None = None
    owner_mode: Annotated[str, Field(title="Owner Mode")]
    partner_application_id: Annotated[
        int | None, Field(title="Partner Application Id")
    ] = None
    phone_e164: Annotated[str | None, Field(title="Phone E164")] = None
    phone_requested_at: Annotated[
        AwareDatetime | None, Field(title="Phone Requested At")
    ] = None
    platform_status: Annotated[
        PlatformStatus | None, Field(title="Platform Status")
    ] = None
    product_interest: Annotated[list[str], Field(title="Product Interest")]
    qualification: Annotated[dict[str, Any], Field(title="Qualification")]
    reply_blocked: Annotated[ReplyBlocked | None, Field(title="Reply Blocked")] = None
    reply_cc: Annotated[list[str] | None, Field(title="Reply Cc")] = None
    reply_channel: Annotated[str | None, Field(title="Reply Channel")] = None
    reply_to: Annotated[ReplyTo | None, Field(title="Reply To")] = None
    reply_via: Annotated[ReplyVia | None, Field(title="Reply Via")] = None
    score: Annotated[int, Field(title="Score")]
    snoozed_until: Annotated[AwareDatetime | None, Field(title="Snoozed Until")]
    source: Annotated[str | None, Field(title="Source")] = "telegram"
    stage: Annotated[str, Field(title="Stage")]
    tg_username: Annotated[str | None, Field(title="Tg Username")]
    unconfirmed_company: Annotated[str | None, Field(title="Unconfirmed Company")] = (
        None
    )
    unread: Annotated[bool | None, Field(title="Unread")] = False
    waiting_since: Annotated[AwareDatetime | None, Field(title="Waiting Since")] = None


class LeadLetterOut(BaseModel):
    """
    The letter the lead was made from: a reference («Открыть письмо»), not a copy of its body.
    """

    inbound_mail_id: Annotated[int, Field(title="Inbound Mail Id")]
    subject: Annotated[str, Field(title="Subject")]


class LeadMyAccess(BaseModel):
    """
    Что этому сотруднику разрешено с лидом (LEAD-CLOSE-PATH): решает сервер, окно «Закрыть»
    только показывает. `led_by_name` — кто ведёт лида, когда это другой человек и закрыть может
    держатель зоны или администратор (история получит «закрыл … (вёл …)»).
    """

    close: Annotated[bool | None, Field(title="Close")] = False
    create_request: Annotated[bool | None, Field(title="Create Request")] = False
    discard: Annotated[bool | None, Field(title="Discard")] = False
    edit: Annotated[bool | None, Field(title="Edit")] = False
    hand_over: Annotated[bool | None, Field(title="Hand Over")] = False
    led_by_name: Annotated[str | None, Field(title="Led By Name")] = None
    led_by_user_id: Annotated[int | None, Field(title="Led By User Id")] = None
    reassign: Annotated[bool | None, Field(title="Reassign")] = False
    reply: Annotated[bool | None, Field(title="Reply")] = False
    request_phone_notice: Annotated[str | None, Field(title="Request Phone Notice")] = (
        None
    )
    return_to_bot: Annotated[bool | None, Field(title="Return To Bot")] = False
    snooze: Annotated[bool | None, Field(title="Snooze")] = False
    take: Annotated[bool | None, Field(title="Take")] = False
    who_can: Annotated[list[PersonRefOut] | None, Field(title="Who Can")] = None


class LeadOriginOut(BaseModel):
    """
    Where the lead came from beyond the channel: form key, landing path, referrer, UTM.
    """

    form: Annotated[str | None, Field(title="Form")] = None
    landing_language: Annotated[str | None, Field(title="Landing Language")] = None
    page: Annotated[str | None, Field(title="Page")] = None
    referrer: Annotated[str | None, Field(title="Referrer")] = None
    utm: Annotated[dict[str, str] | None, Field(title="Utm")] = None


class LeadOut(BaseModel):
    assigned_user_id: Annotated[int | None, Field(title="Assigned User Id")]
    assigned_user_name: Annotated[str | None, Field(title="Assigned User Name")] = None
    can_create_request: Annotated[bool | None, Field(title="Can Create Request")] = (
        False
    )
    can_hand_over: Annotated[bool | None, Field(title="Can Hand Over")] = False
    can_return_to_bot: Annotated[bool | None, Field(title="Can Return To Bot")] = None
    can_take: Annotated[bool | None, Field(title="Can Take")] = False
    client_id: Annotated[int | None, Field(title="Client Id")] = None
    company_name: Annotated[str | None, Field(title="Company Name")] = None
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    discarded_kind: Annotated[DiscardedKind | None, Field(title="Discarded Kind")] = (
        None
    )
    display_name: Annotated[str, Field(title="Display Name")]
    escalation: EscalationOut | None = None
    handoff_note: HandoffNote | None = None
    has_email: Annotated[bool | None, Field(title="Has Email")] = False
    has_phone: Annotated[bool | None, Field(title="Has Phone")] = False
    has_telegram: Annotated[bool | None, Field(title="Has Telegram")] = False
    id: Annotated[int, Field(title="Id")]
    is_test: Annotated[bool | None, Field(title="Is Test")] = False
    language: Annotated[str, Field(title="Language")]
    last_lead_msg_at: Annotated[AwareDatetime | None, Field(title="Last Lead Msg At")]
    lost_reason: Annotated[str | None, Field(title="Lost Reason")] = None
    lost_reason_code: Annotated[str | None, Field(title="Lost Reason Code")] = None
    lost_reason_names: LocalizedName | None = None
    need_summary: Annotated[str | None, Field(title="Need Summary")]
    owner_mode: Annotated[str, Field(title="Owner Mode")]
    platform_status: Annotated[
        PlatformStatus | None, Field(title="Platform Status")
    ] = None
    product_interest: Annotated[list[str], Field(title="Product Interest")]
    reply_blocked: Annotated[ReplyBlocked | None, Field(title="Reply Blocked")] = None
    reply_channel: Annotated[str | None, Field(title="Reply Channel")] = None
    reply_via: Annotated[ReplyVia | None, Field(title="Reply Via")] = None
    score: Annotated[int, Field(title="Score")]
    source: Annotated[str | None, Field(title="Source")] = "telegram"
    stage: Annotated[str, Field(title="Stage")]
    unconfirmed_company: Annotated[str | None, Field(title="Unconfirmed Company")] = (
        None
    )
    unread: Annotated[bool | None, Field(title="Unread")] = False
    waiting_since: Annotated[AwareDatetime | None, Field(title="Waiting Since")] = None


class LeadSpend(BaseModel):
    calls: Annotated[int, Field(title="Calls")]
    cost_usd: Annotated[float, Field(title="Cost Usd")]
    lead_id: Annotated[int, Field(title="Lead Id")]
    lead_name: Annotated[str | None, Field(title="Lead Name")] = None


class LocalizedName(BaseModel):
    en: Annotated[str, Field(title="En")]
    ru: Annotated[str, Field(title="Ru")]
    uz: Annotated[str, Field(title="Uz")]


class LocalizedText(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    en: Annotated[str, Field(title="En")]
    ru: Annotated[str, Field(title="Ru")]
    uz: Annotated[str, Field(title="Uz")]


class MailSenderRule(BaseModel):
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    created_by: Annotated[str | None, Field(title="Created By")] = None
    """
    Кто создал (имя сотрудника)
    """
    id: Annotated[int, Field(title="Id")]
    pattern: Annotated[str, Field(title="Pattern")]
    """
    Адрес `ivan@firma.uz` или домен `firma.uz` (с поддоменами)
    """
    type_code: Annotated[str, Field(title="Type Code")]


class MailSenderRuleList(BaseModel):
    items: Annotated[list[MailSenderRule], Field(title="Items")]


class MailSenderRuleOut(BaseModel):
    applied: Annotated[int, Field(title="Applied")]
    """
    Сколько открытых писем «Новые» получили тип по этому правилу
    """
    caution: Annotated[Caution | None, Field(title="Caution")] = None
    """
    `public_domain` — шаблон на публичный почтовый сервис (gmail.com, mail.ru …): правило поймает письма кого угодно
    """
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    created_by: Annotated[str | None, Field(title="Created By")] = None
    """
    Кто создал (имя сотрудника)
    """
    id: Annotated[int, Field(title="Id")]
    pattern: Annotated[str, Field(title="Pattern")]
    """
    Адрес `ivan@firma.uz` или домен `firma.uz` (с поддоменами)
    """
    type_code: Annotated[str, Field(title="Type Code")]


class MessageContextOut(BaseModel):
    """
    Метка документа у сообщения кабинета (CHAT-1): вид, id в ERP и номер.
    """

    erp_id: Annotated[int, Field(title="Erp Id")]
    kind: Annotated[Kind3, Field(title="Kind")]
    number: Annotated[str, Field(title="Number")]


class MessageMailOut(BaseModel):
    """
    SEND-TRUE-1: state of the letter of a reply by e-mail (`domain/mail_delivery.py`).
    """

    can_resend: Annotated[bool, Field(title="Can Resend")]
    email_log_id: Annotated[int, Field(title="Email Log Id")]
    reason: Annotated[Reason4 | None, Field(title="Reason")]
    state: Annotated[State1, Field(title="State")]


class MessageOut(BaseModel):
    attachments: Annotated[list[dict[str, Any]], Field(title="Attachments")]
    author_name: Annotated[str | None, Field(title="Author Name")] = None
    channel: Annotated[str | None, Field(title="Channel")] = "telegram"
    context: MessageContextOut | None = None
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    id: Annotated[int, Field(title="Id")]
    mail: MessageMailOut | None = None
    meta: Annotated[dict[str, Any], Field(title="Meta")]
    role: Annotated[str, Field(title="Role")]
    sent_by_user_id: Annotated[int | None, Field(title="Sent By User Id")]
    text: Annotated[str, Field(title="Text")]


class MessengerHolder(BaseModel):
    """
    The contact who already holds the lead's messenger account.
    """

    client_name: Annotated[str, Field(title="Client Name")]
    contact_id: Annotated[int, Field(title="Contact Id")]
    contact_name: Annotated[str, Field(title="Contact Name")]


class Mode(StrEnum):
    local = "local"
    erp = "erp"


class ModelChangeResult(BaseModel):
    alias: Annotated[str, Field(title="Alias")]
    key_source: Annotated[KeySource, Field(title="Key Source")]
    model: Annotated[str, Field(title="Model")]
    provider: Annotated[str, Field(title="Provider")]
    quality_check_recommended: Annotated[bool, Field(title="Quality Check Recommended")]
    reindex_required: Annotated[bool, Field(title="Reindex Required")]


class ModelStatus(BaseModel):
    alias: Annotated[str, Field(title="Alias")]
    api_base: Annotated[str | None, Field(title="Api Base")] = None
    check_stale: Annotated[bool | None, Field(title="Check Stale")] = False
    checked_at: Annotated[AwareDatetime | None, Field(title="Checked At")]
    health: Annotated[Health1, Field(title="Health")]
    health_detail: Annotated[str | None, Field(title="Health Detail")]
    key_last4: Annotated[str | None, Field(title="Key Last4")] = None
    key_source: Annotated[KeySource | None, Field(title="Key Source")] = None
    model: Annotated[str | None, Field(title="Model")]
    provider: Annotated[str | None, Field(title="Provider")]
    provider_problem: Annotated[
        ProviderProblem | None, Field(title="Provider Problem")
    ] = None
    today_usd: Annotated[float, Field(title="Today Usd")]


class ModelTestResult(BaseModel):
    alias: Annotated[str, Field(title="Alias")]
    cost_usd: Annotated[float | None, Field(title="Cost Usd")]
    detail: Annotated[str | None, Field(title="Detail")]
    latency_ms: Annotated[int, Field(title="Latency Ms")]
    ok: Annotated[bool, Field(title="Ok")]


class MoreAction(StrEnum):
    enter_key = "enter_key"
    enter_token = "enter_token"
    recheck = "recheck"
    reconnect = "reconnect"
    open_settings = "open_settings"
    write_owner = "write_owner"
    write_hosting = "write_hosting"
    disable_provider = "disable_provider"
    open_bus = "open_bus"


class NoteOut(BaseModel):
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    id: Annotated[int, Field(title="Id")]
    text: Annotated[str, Field(title="Text")]
    user_id: Annotated[int | None, Field(title="User Id")]
    visible_to_bot: Annotated[bool, Field(title="Visible To Bot")]


class Notice(StrEnum):
    numbers_removed = "numbers_removed"
    new_numbers = "new_numbers"


class NoticeOut(BaseModel):
    channel: Annotated[Channel, Field(title="Channel")]
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    error: Annotated[str | None, Field(title="Error")] = None
    error_text: Annotated[str | None, Field(title="Error Text")] = None
    id: Annotated[int, Field(title="Id")]
    sent_at: Annotated[AwareDatetime | None, Field(title="Sent At")] = None
    status: Annotated[Status10, Field(title="Status")]


class OffsiteCheckOut(BaseModel):
    """
    Итог «Проверить» внешней копии (OPS-GDRIVE-2, OPS-YADISK): `reason` — `ok` или что исправить.

    Google Drive: `key_rejected`, `drive_api_disabled`, `folder_not_found`, `not_folder`,
    `not_shared_drive`, `read_only`. Яндекс Диск: `auth_failed` (логин или пароль приложения не
    приняты), `not_app_password` (введён не пароль приложения), `webdav_forbidden` (доступ по WebDAV
    закрыт администратором Яндекс 360), `not_folder`, `no_space`. `network` — сервис не ответил.
    """

    checked_at: Annotated[AwareDatetime, Field(title="Checked At")]
    folder_name: Annotated[str | None, Field(title="Folder Name")]
    ok: Annotated[bool, Field(title="Ok")]
    reason: Annotated[str, Field(title="Reason")]


class OffsiteStatusOut(BaseModel):
    """
    Внешняя копия бэкапов: выбранный провайдер (`gdrive` или `yandex`) и его настройка.

    Секреты не возвращаются: у Google — адрес аккаунта и `key_suffix` (последние 4 символа ID
    ключа),
    у Яндекса — логин и `app_password_configured` (пароль приложения задан, без символов).
    `delivered_at` и `last_check` — выбранного провайдера; `default_folder_path` — папка на Диске
    по умолчанию (`RailTech-backups/<окружение>`).
    """

    app_password_configured: Annotated[bool, Field(title="App Password Configured")]
    app_password_updated_at: Annotated[
        AwareDatetime | None, Field(title="App Password Updated At")
    ]
    client_email: Annotated[str, Field(title="Client Email")]
    configured: Annotated[bool, Field(title="Configured")]
    default_folder_path: Annotated[str, Field(title="Default Folder Path")]
    delivered_at: Annotated[AwareDatetime | None, Field(title="Delivered At")]
    folder_id: Annotated[str, Field(title="Folder Id")]
    folder_path: Annotated[str, Field(title="Folder Path")]
    key_suffix: Annotated[str | None, Field(title="Key Suffix")]
    key_updated_at: Annotated[AwareDatetime | None, Field(title="Key Updated At")]
    last_check: OffsiteCheckOut | None
    login: Annotated[str, Field(title="Login")]
    provider: Annotated[Provider, Field(title="Provider")]
    secrets_enabled: Annotated[bool, Field(title="Secrets Enabled")]


class Outcome(StrEnum):
    """
    registered — ВХ, lead — лид или заметка, replied — ответ отправлен, archived — в архив с причиной, price — прайс или КП поставщика загружен, handled — переданное письмо обработал исполнитель; `null` у писем, разобранных до W18A-P2-3
    """

    registered = "registered"
    lead = "lead"
    replied = "replied"
    archived = "archived"
    price = "price"
    handled = "handled"


class Owner(StrEnum):
    """
    Кто исправляет; нет — исправлять нечего
    """

    admin = "admin"
    owner = "owner"
    hosting = "hosting"
    provider = "provider"


class Owner1(StrEnum):
    admin = "admin"
    owner = "owner"
    hosting = "hosting"
    provider = "provider"


class PartnerHandoffOut(BaseModel):
    """
    `created = false` — лид уже был передан как партнёр: возвращена первая заявка, второй не
    заведено.
    """

    application_id: Annotated[int, Field(title="Application Id")]
    created: Annotated[bool | None, Field(title="Created")] = True
    lead_id: Annotated[int, Field(title="Lead Id")]


class PartnerRequestContact(BaseModel):
    email: Annotated[str, Field(title="Email")]
    full_name: Annotated[str, Field(title="Full Name")]


class PartnerRequestOut(BaseModel):
    """
    Партнёр из ERP, похожий на этого клиента: ждёт решения менеджера (PART-CRM).

    Совпадение по ИНН или паре «страна + рег. номер» не привязывает клиента само: менеджер
    подтверждает («Это та же компания») или заводит нового клиента.
    """

    company_name: Annotated[str, Field(title="Company Name")]
    contacts: Annotated[list[PartnerRequestContact], Field(title="Contacts")]
    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    erp_company_id: Annotated[int, Field(title="Erp Company Id")]
    id: Annotated[int, Field(title="Id")]
    matched_by: Annotated[str, Field(title="Matched By")]
    request: Annotated[bool | None, Field(title="Request")] = False


class PasswordReset(BaseModel):
    temporary_password: Annotated[str, Field(title="Temporary Password")]


class PasswordSource(StrEnum):
    db = "db"
    env = "env"
    none = "none"


class PersonRefOut(BaseModel):
    id: Annotated[int, Field(title="Id")]
    name: Annotated[str, Field(title="Name")]


class PhoneRequestOut(BaseModel):
    """
    «Запросить номер» (КАН-4): `sent` — просьба ушла каналом `channel`; иначе `reason` — номер
    уже есть (`phone_known`) или клиента просили недавно (`recent`).
    """

    channel: Annotated[Channel2 | None, Field(title="Channel")] = None
    reason: Annotated[Reason5 | None, Field(title="Reason")] = None
    sent: Annotated[bool, Field(title="Sent")]


class PlatformStatus(StrEnum):
    new = "new"
    dialog = "dialog"
    wants_quote = "wants_quote"
    no_answer = "no_answer"
    client = "client"
    lost = "lost"
    handed_partner = "handed_partner"


class ProductOut(BaseModel):
    description: Annotated[str | None, Field(title="Description")]
    is_active: Annotated[bool, Field(title="Is Active")]
    key: Annotated[str, Field(title="Key")]
    name: Annotated[str, Field(title="Name")]


class ProfilePublishOut(BaseModel):
    """
    Итог последней публикации профиля в Telegram; `error` — код, текст — на фронте.
    """

    at: Annotated[AwareDatetime, Field(title="At")]
    changed: Annotated[int, Field(title="Changed")]
    error: Annotated[Error1 | None, Field(title="Error")]
    ok: Annotated[bool, Field(title="Ok")]
    retry_after: Annotated[int | None, Field(title="Retry After")]


class Provider(StrEnum):
    gdrive = "gdrive"
    yandex = "yandex"


class ProviderKeyResult(BaseModel):
    checked: Annotated[bool, Field(title="Checked")]
    """
    Провайдер сразу проверен после смены ключа
    """
    provider: Annotated[str, Field(title="Provider")]
    roles: Annotated[list[ModelChangeResult], Field(title="Roles")]


class ProviderProblem(StrEnum):
    key_rejected = "key_rejected"
    quota = "quota"
    unavailable = "unavailable"


class ProviderToday(BaseModel):
    limit_usd: Annotated[float, Field(title="Limit Usd")]
    provider: Annotated[str, Field(title="Provider")]
    spent_usd: Annotated[float, Field(title="Spent Usd")]


class Reason(StrEnum):
    """
    Почему не дойдёт: все пути выключены / пути включены, но адресатов нет
    """

    no_paths = "no_paths"
    no_recipients = "no_recipients"


class Reason1(StrEnum):
    domain_not_found = "domain_not_found"
    mailbox_not_found = "mailbox_not_found"
    mailbox_full = "mailbox_full"
    rejected = "rejected"
    other = "other"


class Reason3(StrEnum):
    in_work_by_other = "in_work_by_other"
    handled = "handled"
    registering = "registering"
    missing = "missing"


class Reason4(StrEnum):
    refused = "refused"
    mailbox_not_found = "mailbox_not_found"
    domain_not_found = "domain_not_found"
    mailbox_full = "mailbox_full"
    unreachable = "unreachable"
    not_configured = "not_configured"
    other = "other"


class Reason5(StrEnum):
    phone_known = "phone_known"
    recent = "recent"


class RefusalReason(StrEnum):
    domain_not_found = "domain_not_found"
    mailbox_not_found = "mailbox_not_found"
    mailbox_full = "mailbox_full"
    rejected = "rejected"
    other = "other"


class ReplyBlocked(StrEnum):
    no_consent = "no_consent"
    no_email_consent = "no_email_consent"
    email_undeliverable = "email_undeliverable"
    phone_only = "phone_only"
    no_contact = "no_contact"


class ReplyTemplateOut(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    id: Annotated[int, Field(title="Id")]
    text: LocalizedText
    title: Annotated[str, Field(max_length=120, min_length=1, title="Title")]
    updated_at: Annotated[AwareDatetime, Field(title="Updated At")]


class ReplyTo(StrEnum):
    email = "email"
    telegram = "telegram"


class ReplyVia(StrEnum):
    telegram = "telegram"
    cabinet = "cabinet"
    email = "email"


class Result(StrEnum):
    ok = "ok"
    not_set = "not_set"
    unreachable = "unreachable"
    bad_status = "bad_status"
    not_cabinet = "not_cabinet"


class SandboxReply(BaseModel):
    buttons: Annotated[list[str], Field(title="Buttons")]
    text: Annotated[str, Field(title="Text")]


class SandboxTurnOut(BaseModel):
    replies: Annotated[list[SandboxReply], Field(title="Replies")]
    why: SandboxWhy


class SandboxWhy(BaseModel):
    """
    Почему бот так ответил: решение, причина, документы базы знаний, сработавшие триггеры.
    """

    best_score: Annotated[float | None, Field(title="Best Score")]
    decision: Annotated[str, Field(title="Decision")]
    documents: Annotated[list[str], Field(title="Documents")]
    priority: Annotated[str | None, Field(title="Priority")]
    reason: Annotated[str | None, Field(title="Reason")]
    triggers: Annotated[list[str], Field(title="Triggers")]


class SearchHitOut(BaseModel):
    chunk_id: Annotated[int, Field(title="Chunk Id")]
    content: Annotated[str, Field(title="Content")]
    document_id: Annotated[int, Field(title="Document Id")]
    document_title: Annotated[str, Field(title="Document Title")]
    heading_path: Annotated[str | None, Field(title="Heading Path")]
    rrf_score: Annotated[float, Field(title="Rrf Score")]
    similarity: Annotated[float | None, Field(title="Similarity")]


class SearchResponse(BaseModel):
    best_score: Annotated[float | None, Field(title="Best Score")]
    confident: Annotated[bool, Field(title="Confident")]
    hits: Annotated[list[SearchHitOut], Field(title="Hits")]
    language: Annotated[str, Field(title="Language")]
    min_score: Annotated[float, Field(title="Min Score")]


class Security(StrEnum):
    ssl = "ssl"
    starttls = "starttls"


class Security1(StrEnum):
    starttls = "starttls"
    ssl = "ssl"
    none = "none"


class SenderCheck(StrEnum):
    """
    Правило «отправитель → тип» не применено: `unverified` — отправитель не подтверждён (SPF/DKIM/DMARC не прошли), `unknown` — проверить нельзя (нет заголовка `Authentication-Results`)
    """

    unverified = "unverified"
    unknown = "unknown"


class SentViaEnum(StrEnum):
    email = "email"
    telegram = "telegram"


class ServiceCheckOut(BaseModel):
    checked_at: Annotated[AwareDatetime, Field(title="Checked At")]
    error: Annotated[str | None, Field(title="Error")]
    latency_ms: Annotated[int | None, Field(title="Latency Ms")]
    status: Annotated[Status12, Field(title="Status")]
    summary: Annotated[str, Field(title="Summary")]
    tier: Annotated[Tier, Field(title="Tier")]


class ServiceDayOut(BaseModel):
    day: Annotated[date, Field(title="Day")]
    fail: Annotated[int, Field(title="Fail")]
    ok: Annotated[int, Field(title="Ok")]
    unknown: Annotated[int, Field(title="Unknown")]
    uptime: Annotated[float | None, Field(title="Uptime")]
    warn: Annotated[int, Field(title="Warn")]


class ServiceGroupOut(BaseModel):
    """
    Одна причина — одна строка «Требует внимания»: сервисы с общим корнем свёрнуты вместе.
    """

    action: Annotated[Action2 | None, Field(title="Action")]
    affected: Annotated[list[str], Field(title="Affected")]
    """
    Что перестало работать — функции списком
    """
    detail: Annotated[str | None, Field(title="Detail")]
    """
    Что сделать и кому передать
    """
    flaps_24h: Annotated[int, Field(title="Flaps 24H")]
    """
    Провалов за сутки по сервисам причины (наибольшее)
    """
    headline: Annotated[str, Field(title="Headline")]
    """
    Что случилось одной фразой, без сырых ответов провайдера
    """
    id: Annotated[str, Field(title="Id")]
    """
    Корень причины (`cause_key`), стабильный ключ строки
    """
    message: Annotated[str | None, Field(title="Message")]
    """
    Готовый текст владельцу или хостингу — копируется, сам не отправляется
    """
    more_actions: Annotated[list[MoreAction], Field(title="More Actions")]
    owner: Annotated[Owner1 | None, Field(title="Owner")]
    service_keys: Annotated[list[str], Field(title="Service Keys")]
    since: Annotated[AwareDatetime | None, Field(title="Since")]
    state: Annotated[State2, Field(title="State")]
    technical: Annotated[list[str], Field(title="Technical")]
    """
    Сырой текст проверки, секреты замаскированы; показывается свёрнутым
    """
    titles: Annotated[list[str], Field(title="Titles")]


class ServiceSwitchOut(BaseModel):
    """
    Выключатель сервиса: доступен ли, выключен ли вручную, что произойдёт при выключении.
    """

    available: Annotated[bool, Field(title="Available")]
    changed_at: Annotated[AwareDatetime | None, Field(title="Changed At")]
    changed_by: Annotated[str | None, Field(title="Changed By")]
    disabled: Annotated[bool, Field(title="Disabled")]
    effect: Annotated[str, Field(title="Effect")]
    kind: Annotated[Kind4, Field(title="Kind")]
    problem: Annotated[str | None, Field(title="Problem")]
    reason: Annotated[str | None, Field(title="Reason")]


class SettingsResponse(BaseModel):
    schemas: Annotated[dict[str, dict[str, Any]], Field(title="Schemas")]
    values: Annotated[dict[str, dict[str, Any]], Field(title="Values")]


class SettingsSource(StrEnum):
    db = "db"
    env = "env"
    none = "none"


class SetupChecklist(BaseModel):
    done: Annotated[int, Field(title="Done")]
    items: Annotated[list[ChecklistItem], Field(title="Items")]
    total: Annotated[int, Field(title="Total")]


class SetupState(BaseModel):
    company_name: Annotated[str | None, Field(title="Company Name")] = ""
    needs_setup: Annotated[bool, Field(title="Needs Setup")]


class SmtpCheckOut(BaseModel):
    """
    Итог «Проверить связь»: приветствие сервера, выполнен ли вход, время ответа.
    """

    authenticated: Annotated[bool, Field(title="Authenticated")]
    latency_ms: Annotated[int, Field(title="Latency Ms")]
    server: Annotated[str, Field(title="Server")]


class SmtpMissedCancelledOut(BaseModel):
    cancelled: Annotated[int, Field(ge=0, title="Cancelled")]


class SmtpMissedFailure(BaseModel):
    id: Annotated[int, Field(title="Id")]
    reason: Annotated[str, Field(title="Reason")]
    """
    Code: why it was not issued
    """
    to_email: Annotated[str, Field(title="To Email")]


class SmtpMissedItem(BaseModel):
    """
    A letter or a portal invitation that waits for «Отправить»; `id` is its journal row.
    """

    created_at: Annotated[AwareDatetime, Field(title="Created At")]
    id: Annotated[int, Field(title="Id")]
    kind: Annotated[str, Field(title="Kind")]
    """
    Purpose code, the same as in the delivery journal
    """
    link_expired: Annotated[bool, Field(title="Link Expired")]
    """
    The link in the letter no longer works
    """
    previous_email: Annotated[str | None, Field(title="Previous Email")]
    """
    The address of the old letter, when the contact's one changed
    """
    subject: Annotated[str, Field(title="Subject")]
    to_email: Annotated[str, Field(title="To Email")]
    """
    Where it goes now; empty - the contact has no e-mail
    """
    to_name: Annotated[str | None, Field(title="To Name")]
    unreadable: Annotated[bool, Field(title="Unreadable")]
    """
    The kept text does not open: it can only be dropped
    """


class SmtpMissedKind(BaseModel):
    count: Annotated[int, Field(ge=1, title="Count")]
    kind: Annotated[str, Field(title="Kind")]


class SmtpMissedListOut(BaseModel):
    """
    The waiting batch (MAIL-MISSED-LIST-1): what «Отправить» can take, and the count by kind.
    """

    items: Annotated[list[SmtpMissedItem], Field(title="Items")]
    kinds: Annotated[list[SmtpMissedKind], Field(title="Kinds")]


class SmtpMissedOut(BaseModel):
    """
    Пропущенные письма снова в очереди (СЦ-3): сколько писем и приглашений принято.
    """

    failed: Annotated[list[SmtpMissedFailure], Field(title="Failed")]
    """
    Invitations that were not issued: they keep waiting
    """
    queued: Annotated[int, Field(ge=0, title="Queued")]


class SmtpReadyOut(BaseModel):
    """
    Почта настроена (D17G-2): только признак, без адреса сервера и логина — любому сотруднику.
    """

    configured: Annotated[bool, Field(title="Configured")]


class SmtpStatusOut(BaseModel):
    """
    Коннектор «Почта» (M3-CRM-08): пароль не возвращается — только «задан» и `last4`.
    """

    configured: Annotated[bool, Field(title="Configured")]
    documents_missed: Annotated[int | None, Field(ge=0, title="Documents Missed")] = 0
    from_email: Annotated[str, Field(title="From Email")]
    from_name: Annotated[str, Field(title="From Name")]
    host: Annotated[str, Field(title="Host")]
    missed: Annotated[int | None, Field(ge=0, title="Missed")] = 0
    password_configured: Annotated[bool, Field(title="Password Configured")]
    password_last4: Annotated[str | None, Field(title="Password Last4")]
    password_source: Annotated[PasswordSource, Field(title="Password Source")]
    password_updated_at: Annotated[
        AwareDatetime | None, Field(title="Password Updated At")
    ]
    port: Annotated[int, Field(title="Port")]
    secrets_enabled: Annotated[bool, Field(title="Secrets Enabled")]
    security: Annotated[Security1, Field(title="Security")]
    settings_source: Annotated[SettingsSource, Field(title="Settings Source")]
    username: Annotated[str, Field(title="Username")]
    username_source: Annotated[UsernameSource, Field(title="Username Source")]


class Source(StrEnum):
    """
    Откуда статус: том backup-контейнера (dev) или бакет `backups` RustFS (прод)
    """

    volume = "volume"
    rustfs = "rustfs"


class Source1(StrEnum):
    """
    `saved` — задан администратором, `env` — из окружения сервера (CABINET_DOMAIN), `none` — нет
    """

    saved = "saved"
    env = "env"
    none = "none"


class Source2(StrEnum):
    crm = "crm"
    erp = "erp"
    eds = "eds"


class Source3(StrEnum):
    """
    Кто проверяет: CRM сама или передаёт ERP
    """

    crm = "crm"
    erp = "erp"


class Source4(StrEnum):
    """
    Кто выбрал: правило отправителя, помощник (человек подтверждает) или человек
    """

    rule = "rule"
    ai = "ai"
    manual = "manual"


class Source5(StrEnum):
    db = "db"
    env = "env"
    none = "none"


class SpendDay(BaseModel):
    day: Annotated[date, Field(title="Day")]
    test_usd: Annotated[float, Field(title="Test Usd")]
    work_usd: Annotated[float, Field(title="Work Usd")]


class SpendReport(BaseModel):
    avg_per_lead_usd: Annotated[float, Field(title="Avg Per Lead Usd")]
    by_kind: Annotated[list[SpendSlice], Field(title="By Kind")]
    by_purpose: Annotated[list[SpendSlice], Field(title="By Purpose")]
    daily_usd: Annotated[float, Field(title="Daily Usd")]
    days: Annotated[int, Field(title="Days")]
    leads: Annotated[int, Field(title="Leads")]
    providers: Annotated[list[ProviderToday], Field(title="Providers")]
    series: Annotated[list[SpendDay], Field(title="Series")]
    today_usd: Annotated[float, Field(title="Today Usd")]
    top_leads: Annotated[list[LeadSpend], Field(title="Top Leads")]
    total_usd: Annotated[float, Field(title="Total Usd")]


class SpendSlice(BaseModel):
    calls: Annotated[int, Field(title="Calls")]
    cost_usd: Annotated[float, Field(title="Cost Usd")]
    key: Annotated[str, Field(title="Key")]


class SsoTokenResponse(BaseModel):
    token: Annotated[str, Field(title="Token")]


class State(StrEnum):
    """
    Состояние словом: сломано, работает с перебоями, не настроено, выключено намеренно, ожидаемо на стенде, не проверено, работает
    """

    ok = "ok"
    broken = "broken"
    unstable = "unstable"
    degraded = "degraded"
    not_configured = "not_configured"
    disabled = "disabled"
    expected = "expected"
    not_checked = "not_checked"


class State1(StrEnum):
    queued = "queued"
    sent = "sent"
    failed = "failed"


class State2(StrEnum):
    ok = "ok"
    broken = "broken"
    unstable = "unstable"
    degraded = "degraded"
    not_configured = "not_configured"
    disabled = "disabled"
    expected = "expected"
    not_checked = "not_checked"


class Status(StrEnum):
    ok = "ok"
    warn = "warn"
    fail = "fail"
    unknown = "unknown"


class Status1(StrEnum):
    queued = "queued"
    sent = "sent"
    failed = "failed"
    skipped_no_smtp = "skipped_no_smtp"


class Status10(StrEnum):
    queued = "queued"
    sent = "sent"
    failed = "failed"
    skipped = "skipped"


class Status12(StrEnum):
    ok = "ok"
    warn = "warn"
    fail = "fail"
    unknown = "unknown"
    off = "off"


class Status13(StrEnum):
    ok = "ok"
    warn = "warn"
    fail = "fail"
    unknown = "unknown"


class Status14(StrEnum):
    pending = "pending"
    bound = "bound"
    unbound = "unbound"
    removed = "removed"


class Status3(StrEnum):
    ok = "ok"
    degraded = "degraded"
    rate_limited = "rate_limited"


class Status4(StrEnum):
    ok = "ok"
    warn = "warn"
    fail = "fail"
    unknown = "unknown"
    off = "off"


class Status5(StrEnum):
    running = "running"
    done = "done"
    error = "error"


class Status6(StrEnum):
    none = "none"
    done = "done"
    unavailable = "unavailable"
    off = "off"


class Status7(StrEnum):
    ok = "ok"
    off = "off"
    error = "error"
    checking = "checking"


class Status8(StrEnum):
    new = "new"
    in_work = "in_work"
    registering = "registering"
    done = "done"
    spam = "spam"


class SuggestedChannel(StrEnum):
    email = "email"
    telegram = "telegram"
    both = "both"


class System(StrEnum):
    crm = "crm"
    erp = "erp"
    ensemble = "ensemble"


class SystemStatusOut(BaseModel):
    checked_at: Annotated[AwareDatetime, Field(title="Checked At")]
    components: Annotated[list[ComponentStatusOut], Field(title="Components")]
    status: Annotated[Status13, Field(title="Status")]


class TeamMember(BaseModel):
    """
    Сотрудник в выборе («кому передать лида», «исполнитель зоны»): без почты, телефона, ролей.
    """

    full_name: Annotated[str, Field(title="Full Name")]
    id: Annotated[int, Field(title="Id")]
    initials: Annotated[str, Field(max_length=3, title="Initials")]
    position: Annotated[str | None, Field(title="Position")] = None


class TelegramGroupOut(BaseModel):
    access: Annotated[Access, Field(title="Access")]
    announcement: Annotated[str | None, Field(title="Announcement")] = None
    bound_at: Annotated[AwareDatetime | None, Field(title="Bound At")]
    chat_id: Annotated[int, Field(title="Chat Id")]
    chat_type: Annotated[str, Field(title="Chat Type")]
    client_id: Annotated[int | None, Field(title="Client Id")]
    client_name: Annotated[str | None, Field(title="Client Name")]
    code_active: Annotated[bool, Field(title="Code Active")]
    detected_at: Annotated[AwareDatetime, Field(title="Detected At")]
    language: Annotated[Language | None, Field(title="Language")]
    lead_id: Annotated[int | None, Field(title="Lead Id")]
    status: Annotated[Status14, Field(title="Status")]
    title: Annotated[str, Field(title="Title")]
    topic_mode: Annotated[TopicMode, Field(title="Topic Mode")]


class TelegramStatusOut(BaseModel):
    """
    Значение токена сюда не попадает никогда — только `configured` и `last4`.
    """

    channel_can_invite: Annotated[bool | None, Field(title="Channel Can Invite")] = None
    channel_id: Annotated[int | None, Field(title="Channel Id")]
    channel_title: Annotated[str | None, Field(title="Channel Title")]
    configured: Annotated[bool, Field(title="Configured")]
    last4: Annotated[str | None, Field(title="Last4")]
    last_error: Annotated[str | None, Field(title="Last Error")]
    mode: Annotated[str, Field(title="Mode")]
    running: Annotated[bool, Field(title="Running")]
    secrets_enabled: Annotated[bool, Field(title="Secrets Enabled")]
    source: Annotated[Source5, Field(title="Source")]
    updated_at: Annotated[AwareDatetime | None, Field(title="Updated At")]
    username: Annotated[str | None, Field(title="Username")]


class Tier(StrEnum):
    cheap = "cheap"
    heavy = "heavy"
    manual = "manual"


class TokenResponse(BaseModel):
    access_token: Annotated[str, Field(title="Access Token")]
    backup_codes: Annotated[list[str] | None, Field(title="Backup Codes")] = None
    device_token: Annotated[str | None, Field(title="Device Token")] = None
    expires_in: Annotated[int, Field(title="Expires In")]
    must_change_password: Annotated[bool, Field(title="Must Change Password")]
    token_type: Annotated[Literal["bearer"], Field(title="Token Type")] = "bearer"


class TokenSource(StrEnum):
    db = "db"
    env = "env"
    none = "none"


class TopicMode(StrEnum):
    none = "none"
    request = "request"


class UsernameSource(StrEnum):
    db = "db"
    env = "env"
    none = "none"


class WebhookSecretPreviousSource(StrEnum):
    db = "db"
    env = "env"
    none = "none"


class WebhookSecretSource(StrEnum):
    db = "db"
    env = "env"
    none = "none"
