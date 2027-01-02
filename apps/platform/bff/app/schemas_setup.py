"""Модели первого запуска и выдачи временного пароля — схемы `Setup*` и `EmployeeCredentials` из
packages/contracts/openapi/platform-bff.yaml (0.10.0, W13-A4; 0.15.0, W13C-F1)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.refusal import RefusalPerson
from app.schemas_admin import Employee

SetupStepKey = Literal["bot", "erp", "mail", "models", "first_employee"]
SetupStepState = Literal["done", "todo", "unknown"]

# Порядок шагов — как в контракте (W13C-F1): ERP первой, без неё не создать компанию.
STEP_KEYS: tuple[SetupStepKey, ...] = ("erp", "bot", "mail", "models", "first_employee")

# Почему о шаге «своя компания» нет данных: ERP не сопряжена / ERP не ответила.
CompanyBlocker = Literal["erp_not_connected", "erp_unavailable"]

_EMAIL = r"^[^@\s]+@[^@\s]+$"


class SetupState(BaseModel):
    needs_admin: bool
    # «Настройки · Компания» (CRM `company.name`, задача «Н3»): заголовок и вход; пусто — `None`.
    company_name: str | None = None


class SetupAdminIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Код и пароль — секреты: не попадают в repr, журнал и сообщения об ошибках валидации.
    code: SecretStr = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=254, pattern=_EMAIL)
    password: SecretStr = Field(min_length=1, max_length=256)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, name: str) -> str:
        if not name.strip():
            raise ValueError("имя не может быть пустым")
        return name.strip()


class SetupStep(BaseModel):
    key: SetupStepKey
    state: SetupStepState


class SetupCompanyStatus(BaseModel):
    required: bool
    can_setup: bool
    # D26G-6, СЦ-3: шаг «Реквизиты для счетов» — у своей компании есть ИНН, юр. адрес и р/с (ERP)
    bank_details_ready: bool


SetupWizardStepKey = Literal[
    "admin",
    "erp",
    "company",
    "bank",
    "cabinet",
    "bot",
    "mail",
    "models",
    "first_employee",
    "signing",
]


class SetupWizardStep(BaseModel):
    key: SetupWizardStepKey
    state: SetupStepState
    ready: bool
    can: bool
    who_can: list[RefusalPerson] | None
    unnamed_holders: bool = False


class SetupWizard(BaseModel):
    steps: list[SetupWizardStep]
    done: int = Field(ge=0)
    total: int = Field(ge=1)
    complete: bool


class SetupChecklist(BaseModel):
    wizard: SetupWizard
    steps: list[SetupStep]
    done: int = Field(ge=0)
    total: int = Field(ge=5, le=5)
    company: SetupCompanyStatus | None
    company_blocker: CompanyBlocker | None


class SetupCompanyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    inn: str | None = Field(default=None, max_length=20)
    legal_address: str | None = None
    phone: str | None = Field(default=None, max_length=50)
    email: str | None = Field(default=None, max_length=254)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, name: str) -> str:
        if not name.strip():
            raise ValueError("название не может быть пустым")
        return name.strip()


class SetupCompanyCreated(BaseModel):
    id: int
    name: str


class EmployeeCredentials(BaseModel):
    """Сотрудник и его временный пароль: показывается один раз, в журнал и кэш не попадает."""

    employee: Employee
    temporary_password: str = Field(min_length=1)


# --- адрес кабинета клиента (D17G-3) -------------------------------------------------------------

CabinetSource = Literal["saved", "env", "none"]
CabinetCheckResult = Literal["ok", "not_set", "unreachable", "bad_status", "not_cabinet"]


class SetupCabinet(BaseModel):
    url: str | None
    source: CabinetSource
    env_url: str | None


class SetupCabinetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(max_length=500)


class SetupCabinetCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str | None = Field(default=None, max_length=500)


class SetupCabinetCheck(BaseModel):
    result: CabinetCheckResult
    url: str | None
    status_code: int | None
