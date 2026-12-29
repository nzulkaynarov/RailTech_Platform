"""Модели EDS · Создать документ и «Мои документы» (контракт platform-bff.yaml 0.17.0, тег `eds-
documents`).

Ответы BFF — подмножество ответов EDS (`eds.yaml`): документ, шаги маршрута, вложения, строки
реестра. Тела запросов
повторяют ограничения EDS (тема до 300 знаков, текст до 20 000, сумма больше нуля), чтобы отказ
приходил из BFF
до сети; «нужно до» не в прошлом по часовому поясу компании (Asia/Tashkent). Право на тип документа
и сам маршрут решает EDS.
"""

from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, get_args
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.feeds.models import Sources
from app.schemas_signing_block import SigningBlock
from app.test_tag import TestTagged

COMPANY_TZ = ZoneInfo("Asia/Tashkent")

DocumentKind = Literal["memo", "application", "report", "letter_out"]
RegistryKind = Literal[
    "letter_in",
    "letter_out",
    "quote",
    "memo",
    "application",
    "report",
    "contract",
    "invoice",
    "act",
]
DocumentStatus = Literal[
    "draft", "on_approval", "returned", "rejected", "approved", "to_accountant", "paid", "sent"
]
StepStatus = Literal["pending", "current", "approved", "returned", "rejected", "skipped"]
Decision = Literal["approve", "return", "reject"]
StatusFilter = Annotated[str, StringConstraints(pattern=r"^[a-z_]+$", max_length=32)]

DOCUMENT_KINDS: tuple[str, ...] = ("memo", "application", "report", "letter_out")
# Статусы «моих» документов EDS (`GET /documents`): статусы писем реестра (`open`, `resolved`, …)
# этот список не знает и отвечает на них 422.
DOCUMENT_STATUSES: tuple[str, ...] = get_args(DocumentStatus)


class EdsPerson(BaseModel):
    crm_user_id: int
    full_name: str


class EdsSigningHint(BaseModel):
    """Почему «Подписать» не предлагается и кто подпишет по реестру полномочий (СЦ-9)."""

    reason: str | None = None
    signer: EdsPerson | None = None
    #: ГЛ-0: должность подписанта по реестру полномочий
    signer_position: str | None = None
    #: ГЛ-0: подписант — сам спросивший (автор подписывает своё письмо): уведомления ему нет
    signer_is_you: bool = False
    #: SIGN-DEPUTY-2: nobody can sign because of a replacement
    block: SigningBlock | None = None


class EdsMoney(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: str = Field(pattern=r"^\d+\.\d{2}$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")

    @field_validator("amount")
    @classmethod
    def _positive(cls, value: str) -> str:
        if float(value) <= 0:
            raise ValueError("amount must be positive")
        return value


class EdsRecipient(BaseModel):
    """Адресат письма (СУЩ-2.6): компания ERP и человек; название и ИНН — снимок карточки ERP."""

    model_config = ConfigDict(extra="forbid")

    name: str | None
    inn: str | None
    company_id: str | None
    contact_id: str | None


class EdsRecipientIn(BaseModel):
    """Адресат ссылкой: название и ИНН BFF берёт из карточки компании ERP."""

    model_config = ConfigDict(extra="forbid")

    company_id: str = Field(pattern=r"^[0-9]+$")
    contact_id: str | None = Field(default=None, pattern=r"^[0-9]+$")


class EdsFile(BaseModel):
    id: str
    name: str
    content_type: str
    size: int


#: КП-СТАТУС: состояние одобренного КП после отправки (статус КП в ERP); общее для реестра,
#: карточки КП и расчёта
QuoteLifecycle = Literal["sent", "accepted", "declined", "expired", "closed", "withdrawn"]


class EdsDocumentRow(TestTagged):
    kind: RegistryKind
    id: str
    number: str | None
    subject: str
    status: str
    author: EdsPerson | None
    amount: EdsMoney | None
    due_date: date | None
    created_at: datetime
    openable: bool
    project_ref: str | None = None
    #: Исходящее письмо не ушло адресату и отправку не сняли (СЦ-1): остаётся в «Исходящих»
    undelivered: bool = False
    #: Письмо передано на подпись и не подписано (СЦ-8): слово «На подписи» при `status = draft`
    awaiting_signature: bool = False
    #: ГЛ-0: у кого письмо на подписи (реестр «Все документы»)
    signer: EdsPerson | None = None
    #: КП-СТАТУС: состояние одобренного КП после отправки (из ERP); `None` — слово даёт `status`
    quote_state: QuoteLifecycle | None = None
    #: Версия КП, заменившая эту (ERP): вместо слова состояния — «Заменена версией N»
    superseded_by: int | None = None


class EdsDocumentPage(BaseModel):
    items: list[EdsDocumentRow]
    next_cursor: str | None


class EdsRouteStep(BaseModel):
    label: str
    status: StepStatus
    decided_by: EdsPerson | None
    decided_at: datetime | None
    comment: str | None


class EdsDecision(BaseModel):
    round: int
    step: int
    decision: Decision
    comment: str | None
    by: EdsPerson
    at: datetime


class EdsDealRef(BaseModel):
    erp_deal_id: int
    number: str | None


class EdsDocumentBody(BaseModel):
    """Тело письма на бланке (контракт `documents/body.schema.json`); узлы проверяет EDS
    (`rt_docs`)."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    lang: Literal["ru", "uz", "en"]
    page: dict[str, Any] | None = None
    doc: dict[str, Any]


EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class EdsLetterIn(BaseModel):
    """Письмо на бланке (P4): тело блоками, «кому», почта адресата, подписант."""

    model_config = ConfigDict(extra="forbid")

    body: EdsDocumentBody
    recipient_attention: str | None = Field(default=None, max_length=300)
    recipient_email: str | None = Field(default=None, max_length=254, pattern=EMAIL_PATTERN)
    signatory_name: str | None = Field(default=None, max_length=255)
    signatory_position: str | None = Field(default=None, max_length=255)
    # ЕД-6: выбранный подписант (`GET /eds/signers`); имя берёт EDS из справочника
    signer_crm_user_id: int | None = None


class EdsDocumentPdf(BaseModel):
    status: Literal["pending", "ready", "failed"]
    final: bool
    error: str | None
    pages: int | None
    requested_at: datetime
    ready_at: datetime | None
    content_mark: str | None = None


class EdsDocumentMailing(BaseModel):
    id: str
    to: list[str]
    status: Literal["awaiting_pdf", "requested", "sent", "failed"]
    reason: str | None
    requested_by: EdsPerson | None
    requested_at: datetime
    finished_at: datetime | None


class EdsRegistrationRequest(BaseModel):
    by: EdsPerson
    at: datetime


class EdsLetter(BaseModel):
    body: dict[str, Any] | None
    recipient_attention: str | None
    recipient_email: str | None
    signatory_name: str | None
    signatory_position: str | None
    signer_crm_user_id: int | None = None
    pdf: EdsDocumentPdf | None
    mailings: list[EdsDocumentMailing]
    registration_requested: EdsRegistrationRequest | None
    #: Письмо не ушло адресату (СЦ-1): плашка с причиной и действием вверху карточки
    undelivered: bool = False
    #: «Вручено иначе» — когда сотрудник снял отправку почтой
    mail_waived_at: datetime | None = None


class EdsLetterhead(BaseModel):
    configured: bool
    company_name: str | None
    requisites: list[str]
    signatory_name: str | None
    signatory_position: str | None
    has_logo: bool
    updated_at: datetime | None
    #: Почта документооборота подключена (СЦ-1); старая EDS поля не знает — считаем подключённой
    mail_connected: bool = True


class EdsReplyTo(BaseModel):
    """Входящее, на которое отвечает ИСХ (EDS-REPLY-1)."""

    number: str
    subject: str
    path: str


class EdsDocument(BaseModel):
    id: str
    content_mark: str | None = None
    content_changed_at: datetime | None = None
    kind: DocumentKind
    number: str | None
    previous_number: str | None = None
    status: DocumentStatus
    version: int
    subject: str
    text: str
    author: EdsPerson
    addressee: EdsPerson | None
    # Пункт 1.6: согласующие от автора (шаги — в `route`) и получатели копии.
    approvers: list[EdsPerson] = Field(default_factory=list)
    watchers: list[EdsPerson] = Field(default_factory=list)
    amount: EdsMoney | None
    due_date: date | None
    invoice_later: bool = False
    files: list[EdsFile]
    deal: EdsDealRef | None
    recipient: EdsRecipient | None
    route: list[EdsRouteStep]
    decisions: list[EdsDecision]
    can_edit: bool
    created_at: datetime
    updated_at: datetime
    in_reply_to: EdsReplyTo | None = None
    letter: EdsLetter | None = None
    can_register: bool = False
    can_request_registration: bool = False
    #: Передано на подпись и не подписано (СЦ-8): EDS отдаёт признак, BFF не пересчитывает
    awaiting_signature: bool = False
    signed_at: datetime | None = None
    signed_by: EdsPerson | None = None
    signing_authority_id: str | None = None
    signatory_basis: str | None = None
    signatory_basis_text: str | None = None
    acting_for: EdsPerson | None = None
    verification_code: str | None = None
    verification_url: str | None = None
    dispatch_method: str | None = None
    can_sign: bool = False
    signing_hint: EdsSigningHint | None = None
    #: ГЛ-0: автор письма на подписи — «Напомнить», «Отозвать», «Сменить подписанта»
    can_manage_handover: bool = False


class EdsDocumentSignIn(BaseModel):
    """Подписание документа уполномоченным лицом (SIGN-3, ADR-0024)."""

    content_mark: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    authority_id: str | None = None
    dispatch_method: Literal["email", "paper", "courier", "edo", "other"] = "email"
    send: bool = True


def _today() -> date:
    return datetime.now(UTC).astimezone(COMPANY_TZ).date()


def _clean(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("must not be blank")
    return stripped


class _Form(BaseModel):
    """Поля формы документа, общие для создания и сохранения."""

    model_config = ConfigDict(extra="forbid")

    subject: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=20000)
    amount: EdsMoney | None = None
    due_date: date | None = None
    # Б-9: служебка с суммой без счёта партнёра — «счёт придёт позже»
    invoice_later: bool = False
    file_ids: list[str] = Field(default_factory=list, max_length=50)
    erp_deal_id: int | None = None
    recipient: EdsRecipientIn | None = None
    letter: EdsLetterIn | None = None
    # Пункт 1.6 плана: согласующие перед шаблоном и получатели копии (`crm_user_id`) — при отправке.
    approvers: list[Annotated[str, Field(pattern=r"^[0-9]+$")]] | None = Field(
        default=None, max_length=10
    )
    watchers: list[Annotated[str, Field(pattern=r"^[0-9]+$")]] | None = Field(
        default=None, max_length=20
    )
    send: bool = False
    submit: bool = False

    @field_validator("subject", "text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        return _clean(value)

    @field_validator("due_date")
    @classmethod
    def _not_past(cls, value: date | None) -> date | None:
        if value is not None and value < _today():
            raise ValueError("due_date is in the past")
        return value

    @field_validator("file_ids")
    @classmethod
    def _unique_uuids(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        for item in value:
            canonical = str(UUID(item))
            if canonical not in seen:
                seen.append(canonical)
        return seen


class EdsDocumentIn(_Form):
    kind: DocumentKind
    # P8b: «В ответ на ВХ» (только `letter_out`) — номер входящего; id находит BFF, решает EDS.
    in_reply_to_number: str | None = Field(default=None, min_length=1, max_length=32)


class EdsDocumentUpdateIn(_Form):
    pass


class EdsDealOption(BaseModel):
    erp_deal_id: int
    number: str
    title: str
    company: str | None


class EdsDealOptions(BaseModel):
    items: list[EdsDealOption]
    sources: Sources


class EdsSignerChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signer_crm_user_id: int | None = None
