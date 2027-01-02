"""DTO аутентификации, профиля и пользователей (SPEC §10.1)."""

from datetime import date, datetime
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.erp_roles import ErpRoleCode, normalize_erp_roles
from app.domain.mail_delivery import Reason, State
from app.domain.platform_roles import POSITION_MAX_LEN
from app.schemas.user_access import PersonalAccessOut

Role = Literal["admin", "manager", "viewer"]
PlatformSystem = Literal["crm", "erp"]
UiMode = Literal["admin", "manager"]
TgRefusalReason = Literal["not_started", "blocked", "other"]
Language = Literal["ru", "uz", "en"]
# Запись «Что нового» Платформы — по дате выкладки (W-REL).
WHATS_NEW_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


def _crm_only() -> list[PlatformSystem]:
    return ["crm"]


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=256)
    # Метка «запомнить устройство» после второго фактора (ДВ-4): с ней код не спрашивается
    device_token: str | None = Field(default=None, max_length=2048)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 — тип токена, не секрет
    expires_in: int
    must_change_password: bool
    # После второго фактора с «запомнить устройство» — метка на 30 дней (ДВ-4)
    device_token: str | None = None
    # После настройки фактора при входе (ДВ-4б) — резервные коды, показываются один раз
    backup_codes: list[str] | None = None


class SecondFactorChallengeResponse(BaseModel):
    """202 на входе: пароль верен, нужен код второго фактора (ДВ-4); сессии ещё нет.
    `enrollment_required` — фактор обязателен по разделам доступа, но не настроен (ДВ-4б):
    `challenge` годится только для `/auth/login/enroll/*`."""

    second_factor_required: Literal[True] = True
    challenge: str
    enrollment_required: bool = False


class EnrollSetupRequest(BaseModel):
    challenge: str = Field(min_length=1, max_length=2048)
    # Название в приложении-аутентификаторе (компания из «Настройки · Компания»)
    issuer: str = Field(default="", max_length=60)


class EnrollRequest(BaseModel):
    challenge: str = Field(min_length=1, max_length=2048)
    code: str = Field(min_length=6, max_length=16)


class SecondFactorLoginRequest(BaseModel):
    challenge: str = Field(min_length=1, max_length=2048)
    code: str = Field(min_length=6, max_length=16)
    remember_device: bool = False


class CalendarLinkOut(BaseModel):
    # Секрет виден один раз: в CRM остаётся только sha256
    token: str
    issued_at: datetime


class SecondFactorStatusResponse(BaseModel):
    enabled: bool
    enabled_at: datetime | None
    backup_codes_left: int
    # ДВ-4б: фактор обязателен по разделам доступа сотрудника — отключить нельзя
    required: bool = False


class SecondFactorSetupRequest(BaseModel):
    # Название в приложении-аутентификаторе (компания из «Настройки · Компания»)
    issuer: str = Field(default="", max_length=60)


class SecondFactorSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class SecondFactorCodeRequest(BaseModel):
    code: str = Field(min_length=6, max_length=16)


class SecondFactorEnabledResponse(BaseModel):
    backup_codes: list[str]


class StepUpResponse(BaseModel):
    """Свежий код принят (ДВ-4б): токен на 5 минут для заголовка `X-Step-Up-Token`."""

    token: str
    expires_in: int


class SecondFactorResetRequest(BaseModel):
    """Сброс фактора администратором: причина попадает в журнал."""

    reason: str = Field(min_length=3, max_length=500)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


ErpSyncStatus = Literal["ok", "pending", "error", "not_applicable"]


class PlatformRoleRef(BaseModel):
    """Роль Платформы в карточке сотрудника."""

    id: int
    name: str
    system: bool
    code: str | None = None


class TelegramSignalState(BaseModel):
    """Доходит ли сигнал «Новый запрос с сайта» в Telegram (для Главной администратора)."""

    web_lead_reaches_nobody: bool
    recipients: int  # кому адресован сигнал: одному ответственному (1) или некому (0)
    in_telegram: int  # из них у кого Telegram привязан и доставляет
    no_responsible: bool  # ни в «Первом контакте», ни в «Продажах» нет, кому принять запрос
    responsible_invited: bool  # …потому что названный там сотрудник приглашён и ещё не вошёл


class TelegramCheckOut(BaseModel):
    """Итог «Проверить ещё раз»: доставлено или причина (`not_started`, `blocked`, `other` — отказ
    Telegram; `not_linked`, `bot_off`, `inactive`, `temporary` — проверка не состоялась, метка
    не менялась)."""

    delivered: bool
    reason: (
        Literal["not_started", "blocked", "other", "not_linked", "bot_off", "inactive", "temporary"]
        | None
    )
    checked_at: datetime


class PositionNames(BaseModel):
    """Названия должности на трёх языках (пустой перевод — показывать русский)."""

    ru: str
    uz: str = ""
    en: str = ""


class AccessMailOut(BaseModel):
    """SEND-TRUE-1: the sign-in link letter the employee still waits for."""

    kind: Literal["invite", "password_reset"]
    state: State
    reason: Reason | None
    link_expired: bool = False


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    roles: list[str]
    is_active: bool
    tg_user_id: int | None
    must_change_password: bool
    ui_mode: str
    notify_system: bool
    notify_leads: bool
    # GL-2: Telegram по задачам EDS (решения / прочие задачи); колокольчик приходит всегда.
    notify_decisions: bool = True
    notify_tasks: bool = False
    # Когда Telegram последний раз отказал в личном сообщении; None — доставка работает.
    tg_dm_failed_at: datetime | None = None
    # Почему отказал: `not_started` (бот не запущен) | `blocked` (остановил бота) | `other`.
    tg_dm_failed_reason: TgRefusalReason | None = None
    # Куда пользователю можно (FIX-11): `["crm"]` по умолчанию, `["crm", "erp"]` — доступ к ERP
    # выдан. Переход в ERP в шапке — только при "erp" (истина на сервере: без него токен — 403).
    platform_access: list[PlatformSystem] = Field(default_factory=_crm_only)
    # Системные роли бэк-офиса ERP, выданные админом (FIX-63): уходят в провижининг (`role_codes`).
    erp_role_codes: list[ErpRoleCode] = Field(default_factory=list)
    # Роли Платформы — данные (R-1, ADR-0012): непустой набор вычисляет `roles`, `platform_access`
    # и права ERP; пусто — их ведёт админ вручную. Должность — текстом (SPEC-v3 §4.3).
    platform_role_ids: list[int] = Field(default_factory=list)
    platform_role_refs: list[PlatformRoleRef] = Field(default_factory=list)
    # Владелец платформы (ДОСТ-2, ADR-0033 п. 5) и набор, которым заполнена личная строка прав
    # (запомнен, живой связи нет; пусто — набор не один).
    is_platform_owner: bool = False
    applied_set_id: int | None = None
    # Личная строка прав: действующая матрица человека (ADR-0033 п. 2); нет строки — `None`.
    personal_access: PersonalAccessOut | None = None
    # Личной строки нет: матрица по базовым ролям CRM с версией 0; запись с этой версией заведёт
    # строку (`PUT /users/{id}/access`, ACCESS-PERSON-ROW). Есть строка — `None`.
    derived_access: PersonalAccessOut | None = None
    # Строки нет, и лениво её завести нельзя (матрица права не вмещает): `admin` — базовая роль
    # `admin` CRM, `erp_roles` — выбраны роли ERP. Права тогда меняют набором ролей; запись — 409
    # `access_not_derivable`. Иначе `None`.
    derived_access_refusal: Literal["admin", "erp_roles"] | None = None
    # Строки нет: что её заведение добавит сверх прежних прав (`files_upload`, `people_read`,
    # `documents_read`, `kb_read`); пусто — ничего не добавится.
    derived_adds: list[Literal["files_upload", "people_read", "documents_read", "kb_read"]] = Field(
        default_factory=list
    )
    # Итог синхронизации с ERP: `pending` — задача в очереди, `error` — см. `erp_sync_error`,
    # `not_applicable` — доступа к ERP нет.
    erp_sync: ErpSyncStatus = "not_applicable"
    erp_sync_error: str | None = None
    # Должность: выбрана из справочника — название на языке читающего (пустой перевод — русский),
    # иначе прежняя строка как есть.
    position: str | None = None
    # DM-POSITIONS-1: код должности справочника ERP и её названия на трёх языках (если выбрана).
    position_code: str | None = None
    position_names: PositionNames | None = None
    # Служебная учётная запись (ДОСТ-1п): не показывается в командных экранах.
    is_service: bool = False
    # Язык интерфейса сотрудника (CRM-01b): ru|uz|en, по умолчанию ru.
    language: Language = "ru"
    # Профиль, который правит сам сотрудник (W15-H6): телефон, пояс, подпись для писем, ник Telegram
    # (если привязан самим), версия фото (None — фото нет) и замещение на период (включительно).
    phone: str | None = None
    timezone: str = "Asia/Tashkent"
    show_test: bool = False
    tg_username: str | None = None
    avatar_version: int | None = None
    deputy_user_id: int | None = None
    deputy_from: date | None = None
    deputy_to: date | None = None
    # Приветствие и тур первого входа уже показаны («Пропустить» / «Больше не показывать», W15-H7).
    onboarding_done: bool = True
    # Подсказка экрану (ADR-0033 п. 6): читающий может менять этого сотрудника. Только в
    # `GET /users` и `GET /users/{id}`; в остальных ответах `null`. Отказ при записи решает сервер.
    can_manage: bool | None = None
    # Only in `GET /users` and `GET /users/{id}`; null - no letter is waited for.
    access_mail: AccessMailOut | None = None


class PlatformRoleGrantRef(PlatformRoleRef):
    """Роль Платформы с матрицей — только в `/me` (R-2, ADR-0012 п. 5).

    BFF Платформы вычисляет по ней разделы сотрудника (объединение ролей) и «вид» по активной роли.
    У системных ролей — матрица каталога. В `/users` матрицы нет: администратор читает их через
    `/api/v1/platform-roles`.
    """

    # Раздел каталога -> `full|read`; скрытые разделы не перечисляются.
    access: dict[str, Literal["full", "read"]]
    # Поля с ограничением, которые роль видит.
    restricted_fields: list[str]
    # Набор даёт пометку «владелец платформы» (ADR-0033 п. 5)
    grants_owner: bool = False


class MeOut(UserOut):
    """Свой профиль + флаги развёртывания, по которым SPA прячет кнопки (истина — на сервере)."""

    platform_role_refs: list[PlatformRoleGrantRef] = Field(default_factory=list)  # type: ignore[assignment]

    # Имя заместителя (W15-H6), чтобы экран не ходил за справочником.
    deputy_name: str | None = None
    # «Что нового» (W-REL): дата записи, до которой показано окно «Платформа обновлена», и дата
    # последней открытой записи; None — ещё ничего не видел. Только в `/me`: это отметка о себе.
    whats_new_shown: str | None = None
    whats_new_read: str | None = None
    # Ведёт лиды: `user_platform.leads_handled`, как аудитория сигнала о запросах с сайта.
    handles_leads: bool = False


class MePatch(BaseModel):
    """Своё: режим навигации, подписки на личные уведомления бота (Q-010) и профиль (W15-H6).

    Должность, роли и прочее чужое здесь запрещены (`extra=forbid` -> 422): сотрудник правит только
    свой профиль, должность задаёт админ. Пустая строка в `phone` очищает поле.
    Подписи письма в профиле нет: её собирает CRM (SIG-1).
    """

    model_config = ConfigDict(extra="forbid")

    ui_mode: UiMode | None = None
    notify_system: bool | None = None
    notify_leads: bool | None = None
    notify_decisions: bool | None = None
    notify_tasks: bool | None = None
    language: Language | None = None
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    phone: str | None = Field(default=None, max_length=40)
    timezone: str | None = Field(default=None, max_length=64)
    # ТЕСТ-2: показывать тестовые компании и их документы (свой профиль, в журнал).
    show_test: bool | None = None
    # Закрыть приветствие и тур первого входа; снять флаг нельзя, поэтому только `true`.
    onboarding_done: Literal[True] | None = None
    # «Что нового» (W-REL): дата записи (`2026-10-28`), до которой показано окно и открыт раздел.
    # Отметка только растёт: более ранняя дата, чем сохранённая, ничего не меняет.
    whats_new_shown: str | None = Field(default=None, pattern=WHATS_NEW_PATTERN)
    whats_new_read: str | None = Field(default=None, pattern=WHATS_NEW_PATTERN)


class DeputyIn(BaseModel):
    """Замещение на период: `PUT /me/deputy`."""

    deputy_user_id: int = Field(gt=0)
    date_from: date
    date_to: date


class DeputyCandidate(BaseModel):
    id: int
    full_name: str
    position: str | None = None


class TelegramLinkOut(BaseModel):
    """Одноразовая ссылка привязки Telegram: открыть в Telegram или отсканировать QR."""

    url: str
    expires_at: datetime


class CoveredOut(BaseModel):
    """За кого заместитель видит очередь сегодня."""

    user_id: int
    full_name: str
    date_from: date
    date_to: date


class ForgotPasswordRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=255)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=128)
    new_password: str = Field(min_length=1, max_length=256)


class PermissionsResponse(BaseModel):
    roles: list[str]
    permissions: dict[str, dict[str, bool]]


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    full_name: str = Field(min_length=1, max_length=255)
    # Нужны роли CRM или роли Платформы; при непустых `platform_role_ids` роли CRM вычисляются,
    # пустой набор `platform_role_ids` — 422 `roles_required` (R3-D-1).
    roles: list[Role] | None = Field(default=None, min_length=1)
    platform_role_ids: list[int] | None = None
    position: str | None = Field(default=None, max_length=POSITION_MAX_LEN)
    position_code: str | None = Field(
        default=None,
        max_length=50,
        description="Код должности из справочника ERP; неизвестный — 422 `position_unknown`",
    )

    @model_validator(mode="after")
    def _has_roles(self) -> "UserCreate":
        if not (self.roles or self.platform_role_ids):
            raise ValueError("roles or platform roles are required")
        return self


class UserCreated(BaseModel):
    user: UserOut
    temporary_password: str = Field(description="Показывается один раз")


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    roles: list[Role] | None = Field(default=None, min_length=1)
    is_active: bool | None = None
    tg_user_id: int | None = Field(default=None, gt=0)
    clear_tg_user_id: bool = False
    # При деактивации: кому передать лидов, которых ведёт пользователь (ADR-0015).
    transfer_to_user_id: int | None = Field(default=None, gt=0)
    # Доступ к системам (FIX-11): `["crm"]` — только CRM, `["crm", "erp"]` — выдан доступ к ERP.
    # Выдача ставит в очередь провижининг в ERP, снятие — отзыв сессий ERP.
    platform_access: list[PlatformSystem] | None = None

    @field_validator("platform_access")
    @classmethod
    def _crm_is_always_there(
        cls, value: list[PlatformSystem] | None
    ) -> list[PlatformSystem] | None:
        if value is None:
            return None
        if "crm" not in value:
            raise ValueError("platform_access must include 'crm'")
        return sorted(set(value))

    # Роли ERP (FIX-63, Q-FIX50-1 (1)): полный новый набор системных ролей бэк-офиса; `[]` —
    # снять все. Изменение у пользователя с доступом к ERP — повторный провижининг; чужой код — 422.
    erp_role_codes: list[ErpRoleCode] | None = None

    @field_validator("erp_role_codes")
    @classmethod
    def _erp_roles_without_duplicates(
        cls, value: list[ErpRoleCode] | None
    ) -> list[ErpRoleCode] | None:
        if value is None:
            return None
        return cast("list[ErpRoleCode]", normalize_erp_roles(value))

    # Роли Платформы (R-1): полный новый набор id ролей; перекрывает `roles`, `platform_access`,
    # `erp_role_codes`. Пустой набор — 422 `roles_required` (R3-D-1): закрыть доступ — `is_active`.
    platform_role_ids: list[int] | None = Field(
        default=None,
        description=(
            "Полный новый набор ролей Платформы (id). Пустой набор — 422 `roles_required`: "
            "у сотрудника хотя бы одна роль, закрыть доступ — `is_active = false`."
        ),
    )
    # Должность (SPEC-v3 §4.3): пустая строка очищает.
    position: str | None = Field(default=None, max_length=POSITION_MAX_LEN)
    position_code: str | None = Field(
        default=None,
        max_length=50,
        description=(
            "Код должности из справочника ERP; пустая строка снимает код; "
            "неизвестный — 422 `position_unknown`"
        ),
    )
    language: Language | None = None
    # Служебная учётная запись (ДОСТ-1п): тестовый или технический вход, не показывается в команде.
    is_service: bool | None = None
    # Замещение (СОТР-1): администратор ставит или снимает его за сотрудника, который не может сам.
    # Правила те же, что у `PUT /me/deputy` (`services/staff_deputy`): три поля вместе, себя нельзя.
    deputy_user_id: int | None = Field(default=None, gt=0)
    deputy_from: date | None = None
    deputy_to: date | None = None
    clear_deputy: bool = False

    @model_validator(mode="after")
    def _deputy_is_whole(self) -> "UserUpdate":
        period = (self.deputy_user_id, self.deputy_from, self.deputy_to)
        given = [value is not None for value in period]
        if any(given) and not all(given):
            raise ValueError("deputy_user_id, deputy_from and deputy_to go together")
        if self.clear_deputy and any(given):
            raise ValueError("clear_deputy excludes a new deputy")
        return self


class PasswordReset(BaseModel):
    temporary_password: str


class SsoTokenRequest(BaseModel):
    """Тело выдачи SSO-токена; необязательное: без него (или `aud = erp`) — токен для ERP."""

    aud: Literal["erp", "eds"] = "erp"


class SsoTokenResponse(BaseModel):
    token: str
