"""EDS · КП на одобрение и документы на согласовании: схемы `Quote*` и `Memo*` из
packages/contracts/openapi/platform-bff.yaml (0.18.0) и разбор ответов EDS.

BFF не решает: статус маршрута, чек-лист КП, кто может решать шаг и что можно сделать сейчас
считает EDS. Здесь — модели ответов BFF, тела решений (обязательный комментарий проверяется до
сети) и «сырые» модели ответа EDS (`eds.yaml` `Approval`, `Document`) только с нужными полями.
"""

import datetime as dt
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.errors import backend_unavailable
from app.feeds.models import Sources, StepCode
from app.refusal import RefusalPerson
from app.schemas_client_receives import ClientReceives
from app.schemas_eds_documents import (
    EdsDealRef,
    EdsDecision,
    EdsFile,
    EdsMoney,
    EdsPerson,
    EdsRouteStep,
    QuoteLifecycle,
)
from app.schemas_item_ref import ItemRef
from app.schemas_signing_block import SignatureBar, SigningBlock

RouteStatus = Literal["open", "approved", "returned", "rejected"]
#: КП-СТАТУС: что стало с одобренным КП дальше — одно слово состояния везде (карточка, реестр);
#: `None` — КП ещё одобрено и не ушло клиенту, слово даёт статус маршрута
Decision = Literal["approve", "return", "reject"]
Channel = Literal["telegram", "cabinet", "email"]
ChecklistCode = Literal["visa_goods", "visa_services", "margin", "due"]
MemoKind = Literal["memo", "application", "report"]
MEMO_KINDS: tuple[MemoKind, ...] = ("memo", "application", "report")
DocumentStatus = Literal[
    "draft", "on_approval", "returned", "rejected", "approved", "to_accountant", "paid", "sent"
]

# --- ответ BFF: КП --------------------------------------------------------------------------------


class QuoteApprovalRow(BaseModel):
    id: str
    number: str
    version: int
    superseded_by: int | None
    request_number: str | None
    client_name: str | None
    total: EdsMoney | None
    due: dt.date | None
    status: RouteStatus
    #: КП-СТАТУС: состояние после одобрения (отправлено, принято, отклонено, истекло, закрыто)
    quote_state: QuoteLifecycle | None = None
    can_decide: bool
    outgoing_number: str | None
    created_at: dt.datetime


class QuoteApprovalPage(BaseModel):
    items: list[QuoteApprovalRow]
    next_cursor: str | None


class QuoteLineMismatch(BaseModel):
    """СОПОСТ-1: единица есть и у клиента, и в карточке, а числа разные."""

    unit: str
    asked: str
    card: str


class QuoteLine(BaseModel):
    position: int
    name: str
    #: СОПОСТ-1: слова клиента, если строка сопоставлена с карточкой и название карточки другое
    asked_name: str | None = None
    #: СОПОСТ-1: расхождение чисел с единицами у клиента и в карточке (пусто — совпало)
    mismatch: list[QuoteLineMismatch] = []
    #: Позиция каталога строки (ЕД-4)
    item: ItemRef | None = None
    quantity: float
    unit: str | None
    unit_price: str
    amount: str
    lead_time_days: int | None
    optional: bool


class QuoteTotals(BaseModel):
    currency: str
    subtotal: str | None
    vat_rate: str | None
    vat_amount: str | None
    total: str


class QuoteInternal(BaseModel):
    cost: str | None
    margin_amount: str | None
    margin_pct: str
    # «deal» — маржа сделки после всех расходов; None — снимок до РАСЧ-3 (3): всё по строкам КП.
    margin_basis: Literal["deal"] | None = None
    min_margin_pct: str | None
    payment_terms: str | None
    valid_until: dt.date | None
    supplier_price_until: dt.date | None


class QuoteChecklistLine(BaseModel):
    code: ChecklistCode
    ok: bool
    blocking: bool
    by_name: str | None
    at: dt.datetime | None
    # Значение маржи — только с группой `cost_margin`: без неё поле не передаётся совсем.
    value: str | None = None


DeliveryReason = Literal[
    "no_telegram",
    "client_not_in_crm",
    "no_cabinet",
    "no_email",
    "mail_not_configured",
    "mail_failed",
    "below_cost",
    "fx_missing",
    "unpriced_lines",
    "below_floor",
    "not_claimed",
    "no_recipient",
    "send_failed",
]
DeliveryStatus = Literal[
    "sent", "pending", "failed", "skipped", "not_selected", "published", "unknown"
]
DeliveryState = Literal["ready", "sent", "closed"]
SendChannel = Literal["telegram", "email"]


class QuoteChannelReasons(BaseModel):
    telegram: DeliveryReason | None
    cabinet: DeliveryReason | None
    email: DeliveryReason | None


class QuoteMailDocument(BaseModel):
    """Документ товара из позиции КП, видимый клиенту: строка блока «Документы товаров» окна
    отправки (без файла)."""

    id: int
    title: str
    kind_name: str
    number: str
    file_name: str
    size_bytes: int


class QuoteChannels(BaseModel):
    contact_name: str | None
    company_id: int | None = None
    contact_id: int | None = None
    contact_archived: bool = False
    from_name: str | None = None  # OUTBOX: исполнитель заявки — от кого уходит КП
    signature_executor_id: int | None = None  # SIG-3: CRM id того, кто подпишет письмо
    language: str | None = None  # OUTBOX: язык письма получателю
    contact_email: str | None = (
        None  # OUTBOX: адрес получателя, строка «Кому» (как у счёта и договора)
    )
    reply_to: list[str] = []  # OUTBOX: «Ответ придёт» — почта исполнителя заявки
    reply_to_company_mailbox: bool = False  # OUTBOX: к ней добавляется входящий ящик компании
    telegram: bool
    cabinet: bool
    email: bool
    reasons: QuoteChannelReasons


class QuoteDeliveryLine(BaseModel):
    channel: Channel
    status: DeliveryStatus
    reason: DeliveryReason | None
    can_send: bool


HandOverHow = Literal["in_person", "paper", "messenger", "other"]


class QuoteHandedOver(BaseModel):
    """КП передано клиенту вне системы (КЛИЕНТ-ЗА-1): способ, кому, когда, кто записал, файл."""

    how: HandOverHow
    to_name: str
    occurred_on: dt.date | None
    note: str | None
    staff_name: str | None
    file_name: str | None
    file_url: str | None


class QuoteDelivery(BaseModel):
    """Отчёт об отправке одобренного КП по каналам (ERP `send_report`, D17G-2)."""

    state: DeliveryState
    lines: list[QuoteDeliveryLine]
    error: DeliveryReason | None
    can_hand_over: bool
    handed_over: QuoteHandedOver | None
    send_who_can: list[RefusalPerson] = Field(default_factory=list)  # WAY-TAILS-1


#: Не больше документов товаров в одном письме (10 вложений письма минус PDF КП; предел ERP).
MAIL_DOCUMENTS_MAX = 9


class QuoteSendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: SendChannel
    # Документы товаров из окна отправки — вложениями в письмо (только `email`);
    # видимость клиенту проверяет ERP
    document_ids: list[int] = Field(default_factory=list, max_length=MAIL_DOCUMENTS_MAX)
    # Ключ повтора: окно отправки создаёт его при каждом открытии; повтор с тем же ключом
    # (повторное нажатие в том же окне) возвращает первый результат, второе письмо не уходит.
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=100)


class QuoteClientComment(BaseModel):
    """Комментарий к КП из кабинета клиента или ответ менеджера (ERP `client_comments`).

    B-CABFIX-1.
    """

    author: Literal["client", "manager"]
    author_name: str | None
    text: str
    created_at: dt.datetime


class QuoteLetterRef(BaseModel):
    number: str
    path: str


class QuoteCalculator(BaseModel):
    name: str
    zone: Literal["goods", "services"]


class QuoteRequestRef(BaseModel):
    number: str
    title: str | None
    path: str


OnBehalfChannel = Literal["phone", "email", "messenger", "in_person", "paper"]


class OnBehalfRecord(BaseModel):
    """Решение клиента записал сотрудник по подтверждению клиента (A1 волны 18a)."""

    staff_name: str | None
    channel: OnBehalfChannel
    counterparty_person: str
    occurred_on: dt.date | None
    comment: str | None
    evidence_name: str | None
    evidence_url: str | None


class QuoteClientDecision(BaseModel):
    state: Literal["awaiting", "accepted", "rejected", "expired", "withdrawn"]
    decided_at: dt.datetime | None
    reason: str | None
    recorded_by_staff: OnBehalfRecord | None
    can_record: bool
    #: QUOTE-WITHDRAW-REVISE: кто отозвал КП (`withdrawn`) и можно ли «Отозвать и исправить»
    withdrawn_by: str | None = None
    can_withdraw: bool = False
    #: id КП в ERP: «Отозвать и исправить» шлёт его обратно, ERP не даст отозвать другую версию
    erp_quote_id: int | None = None


class QuoteClientLink(BaseModel):
    """Ссылка клиента на КП в Кабинете (ДК-1): состояние, кому ушла, открывал ли."""

    state: Literal["none", "active", "revoked", "expired", "superseded"]
    recipient_hint: str | None
    expires_at: dt.datetime | None
    first_opened_at: dt.datetime | None
    last_opened_at: dt.datetime | None
    can_revoke: bool
    #: WAY-OUT: КП ещё ждёт отправки или ответа клиента, новая отправка даст новую ссылку
    new_link_possible: bool


class QuoteApprovalCard(BaseModel):
    id: str
    number: str
    version: int
    superseded_by: int | None
    round: int
    status: RouteStatus
    #: КП-СТАТУС: состояние после одобрения; `None` — слово даёт `status`
    quote_state: QuoteLifecycle | None = None
    stage: StepCode
    can_decide: bool
    # СЦ-9: шаг замещаемого решает заместитель — «Согласовать за {имя}»; свой шаг — `None`
    acting_for: EdsPerson | None = None
    allowed_decisions: list[Decision]
    approved_late: bool
    outgoing_number: str | None
    created_at: dt.datetime
    ready_at: dt.datetime | None
    due: dt.date | None
    client_name: str | None
    request: QuoteRequestRef | None
    letter: QuoteLetterRef | None
    calculated_by: list[QuoteCalculator]
    snapshot_total: EdsMoney | None
    totals_mismatch: bool
    lines: list[QuoteLine] | None
    totals: QuoteTotals | None
    # Внутренний блок — группа `cost_margin`: без неё поле не передаётся совсем.
    internal: QuoteInternal | None = None
    checklist: list[QuoteChecklistLine]
    steps: list[EdsRouteStep]
    channels: QuoteChannels | None
    # Документы позиций КП, видимые клиенту (правило Кабинета): блок окна отправки; нет — пусто
    mail_documents: list[QuoteMailDocument] = Field(default_factory=list)
    delivery: QuoteDelivery | None
    client_comments: list[QuoteClientComment]
    client_decision: QuoteClientDecision | None = None
    client_link: QuoteClientLink | None = None
    #: REVISE-BEFORE-SEND: одобрено, не отправлено — «Исправить»;
    #: id КП уходит обратно в ERP для сверки версии
    can_revise_before_send: bool = False
    erp_quote_id: int | None = None
    #: Заменяющая версия только в расчёте ERP: маршрута EDS у неё ещё нет
    superseded_in_calc: bool = False
    sources: Sources


# --- ответ BFF: документы на согласовании ---------------------------------------------------------


class MemoApprovalRow(BaseModel):
    id: str
    approval_id: str
    number: str | None
    kind: MemoKind
    subject: str
    author: EdsPerson | None
    amount: EdsMoney | None
    due_date: dt.date | None
    status: RouteStatus
    step_label: str | None
    can_decide: bool
    created_at: dt.datetime


class MemoApprovalPage(BaseModel):
    items: list[MemoApprovalRow]
    next_cursor: str | None


class MemoApprovalCard(BaseModel):
    id: str
    approval_id: str
    number: str | None
    kind: MemoKind
    subject: str
    text: str
    document_status: DocumentStatus
    status: RouteStatus
    round: int
    author: EdsPerson
    addressee: EdsPerson | None
    amount: EdsMoney | None
    due_date: dt.date | None
    files: list[EdsFile]
    deal: EdsDealRef | None
    steps: list[EdsRouteStep]
    accountant_step: bool
    decisions: list[EdsDecision]
    can_decide: bool
    acting_for: EdsPerson | None = None
    allowed_decisions: list[Decision]
    created_at: dt.datetime
    updated_at: dt.datetime


# --- запросы --------------------------------------------------------------------------------------


class _DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    comment: str | None = Field(default=None, max_length=4000)

    @field_validator("comment")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        stripped = value.strip() if value is not None else None
        return stripped or None

    @model_validator(mode="after")
    def _comment_required(self) -> "_DecisionIn":
        # «Вернуть» и «Отклонить» без комментария EDS не принимает; отказ приходит из BFF до сети.
        if self.decision in ("return", "reject") and self.comment is None:
            raise ValueError("comment is required")
        return self

    def for_eds(self) -> dict[str, Any]:
        body: dict[str, Any] = {"decision": self.decision}
        if self.comment is not None:
            body["comment"] = self.comment
        return body


class MemoDecisionIn(_DecisionIn):
    pass


class SigningDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # ADR-0025: виза — «Согласовать» (approve) или «Вернуть с замечанием» (return);
    # подпись — approve или reject.
    decision: Literal["approve", "reject", "return"]
    comment: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _reason_for_reject(self) -> "SigningDecisionIn":
        if self.decision in ("reject", "return") and not (self.comment or "").strip():
            raise ValueError("comment is required for reject and return")
        return self

    def for_eds(self) -> dict[str, Any]:
        return {"decision": self.decision, "comment": self.comment}


class SigningApprovalRow(BaseModel):
    id: UUID
    kind: Literal["quote", "contract", "invoice", "act"]
    # ADR-0025: шаг сотрудника — виза (бухгалтер, юрист) или подпись; `step` — подпись шага.
    action: Literal["visa", "sign"]
    step: str
    number: str
    title: str
    amount: str | None
    currency: str | None
    created_at: dt.datetime
    #: SIGN-DEPUTY-2: the step of a replaced signer; the row may be his deputy's
    block: SigningBlock | None = None
    #: SIGN-DEPUTY-3: the signer may only refuse
    signature_bar: SignatureBar | None = None
    #: SIGN-DEPUTY-3: the step sits with this deputy of the caller, who may take it over
    held_by: str | None = None
    #: the visa the caller puts for another takes this document's signature from them
    visa_bars_signature: bool = False


class SigningApprovalPage(BaseModel):
    items: list[SigningApprovalRow]


class SigningDocument(BaseModel):
    """CONTRACT-SIGN-1: what the visa or signature window shows above the document itself."""

    kind: Literal["quote", "contract", "invoice", "act"]
    number: str
    client_name: str
    deal_number: str | None = None
    #: OUT-A2: what the client gets with our signature
    client_receives: ClientReceives | None = None


class QuoteDecisionIn(_DecisionIn):
    channels: list[Channel] = Field(default_factory=list, max_length=3)
    # Документы товаров из окна одобрения — вложениями в письмо автоотправки (с каналом `email`)
    document_ids: list[int] = Field(default_factory=list, max_length=MAIL_DOCUMENTS_MAX)

    @field_validator("channels")
    @classmethod
    def _unique(cls, value: list[Channel]) -> list[Channel]:
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _channels_only_for_approve(self) -> "QuoteDecisionIn":
        if (self.channels or self.document_ids) and self.decision != "approve":
            raise ValueError("channels are for approve only")
        return self

    def for_eds(self) -> dict[str, Any]:
        body = super().for_eds()
        if self.decision == "approve" and self.channels:
            body["channels"] = self.channels
        return body


# --- ответ EDS (`eds.yaml`, только нужные поля) ---------------------------------------------


class RawPerson(BaseModel):
    crm_user_id: int | None = None
    full_name: str


class RawAssignee(BaseModel):
    permission: str | None = None


class RawStep(BaseModel):
    index: int
    label: str
    assignee: RawAssignee | None = None
    status: Literal["pending", "current", "approved", "returned", "rejected", "skipped"]
    decided_by: RawPerson | None = None
    decided_at: dt.datetime | None = None
    comment: str | None = None


class RawChecklist(BaseModel):
    code: ChecklistCode
    ok: bool
    blocking: bool = True
    by: RawPerson | None = None
    at: dt.datetime | None = None
    value: str | None = None


class RawVisa(BaseModel):
    zone: Literal["goods", "services"]
    by: RawPerson
    at: dt.datetime


class RawSnapshot(BaseModel):
    """`QuoteSnapshot`; поля маржи BFF мог вырезать (нет `cost_margin`) — они необязательны."""

    erp_quote_id: int
    total: str
    currency: str
    client_name: str | None = None
    cost: str | None = None
    margin_amount: str | None = None
    margin_pct: str | None = None
    margin_basis: Literal["deal"] | None = None
    min_margin_pct: str | None = None
    visas: list[RawVisa] = []
    due: dt.date | None = None
    ready_at: dt.datetime | None = None
    valid_until: dt.date | None = None


class RawObject(BaseModel):
    kind: str
    document_id: str | None = None
    number: str | None = None
    erp_quote_id: int | None = None
    quote_number: str | None = None
    quote_version: int | None = None
    erp_deal_id: int | None = None
    deal_number: str | None = None
    superseded_by_version: int | None = None


class RawApproval(BaseModel):
    id: str
    template: Literal["memo", "application", "report", "quote"]
    title: str
    object: RawObject
    status: RouteStatus
    round: int = 1
    steps: list[RawStep] = []
    checklist: list[RawChecklist] = []
    quote: RawSnapshot | None = None
    can_decide: bool = False
    allowed_decisions: list[Decision] = []
    acting_for: RawPerson | None = None
    outgoing_number: str | None = None
    approved_late: bool = False
    created_at: dt.datetime


class RawListItem(BaseModel):
    id: str
    template: Literal["memo", "application", "report", "quote"]
    title: str
    object: RawObject
    status: RouteStatus
    current_step: RawStep | None = None
    created_at: dt.datetime


class RawPage(BaseModel):
    items: list[RawListItem]
    next_cursor: str | None = None


class RawDecision(BaseModel):
    round: int
    step: int
    decision: Decision
    comment: str | None = None
    by: RawPerson
    at: dt.datetime


class RawFile(BaseModel):
    id: str
    name: str
    content_type: str
    size: int


class RawMoney(BaseModel):
    amount: str
    currency: str


class RawDocument(BaseModel):
    id: str
    kind: str
    number: str | None = None
    status: DocumentStatus
    subject: str
    text: str
    author: RawPerson
    addressee: RawPerson | None = None
    amount: RawMoney | None = None
    due_date: dt.date | None = None
    files: list[RawFile] = []
    erp_deal_id: int | None = None
    deal_number: str | None = None
    approval_id: str | None = None
    decisions: list[RawDecision] = []
    created_at: dt.datetime
    updated_at: dt.datetime


def parse[T: BaseModel](model: type[T], raw: Any, what: str) -> T:
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        raise backend_unavailable("eds", f"bad_{what}") from exc


def person(p: RawPerson | None) -> EdsPerson | None:
    if p is None or p.crm_user_id is None:
        return None
    return EdsPerson(crm_user_id=p.crm_user_id, full_name=p.full_name)


def route_step(step: RawStep) -> EdsRouteStep:
    return EdsRouteStep(
        label=step.label,
        status=step.status,
        decided_by=person(step.decided_by),
        decided_at=step.decided_at,
        comment=step.comment,
    )
