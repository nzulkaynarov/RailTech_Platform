"""EDS · Проекты: схемы `Project*` из platform-bff.yaml (0.26.0, D2-5) и разбор ответа ERP.

BFF не решает: шаг пути, статус для клиента, «проблемы» и действия, доступные сотруднику сейчас
(`actions`, `can_create_contract`, `act_blocker`), считает ERP (`GET /crm/projects/`). Здесь —
модели ответа BFF (с номерами ПР и ЗВ, которых у сделки в ERP нет, B-010), тела действий (причина
отказа проверяется до сети) и «сырые» модели ответа ERP только с нужными полями.
"""

import datetime as dt
from typing import Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from app.errors import backend_unavailable
from app.refusal import RefusalPerson, who_can_of
from app.schemas_client_receives import ProjectClientReceives
from app.schemas_do_not_work import DoNotWork
from app.schemas_mail_delivery import LetterMail
from app.schemas_signing_block import SignatureBar, SigningBlock
from app.test_tag import TestTagged

ProjectStage = Literal["CONTRACT", "PAYMENT", "DONE"]
ClientStatus = Literal[
    "contract_preparing",
    "contract_review",
    "contract_signing",
    "awaiting_payment",
    "fulfilling",
    "awaiting_acceptance",
    "done",
]
ProjectProblem = Literal["no_contract", "contract_rejected", "act_returned", "invoice_overdue"]
ContractWord = Literal[
    "project", "client_agreed", "issued_at_operator", "signed", "rejected", "cancelled"
]
InvoiceWord = Literal["to_issue", "issued", "partial", "paid", "overdue", "cancelled"]
ActWord = Literal["project", "returned", "issued", "signed", "cancelled"]
ContractAction = Literal[
    "send_to_client",
    "client_agreed",
    "reject",
    "revise",
    "mark_issued",
    # ДОК-10: договор по утверждённому шаблону
    "sign_ours",
    "request_deviation",
    "decide_deviation",
    # ДС-1: срок договора
    "decline_renewal",
    "restore_renewal",
    "renew",
    "send_new_edition",
    # ДП-1: «Подписан» заметкой; ответ ответственного на замечания контрагента и решение директора
    "mark_signed",
    "remark_vote",
    "remark_decide",
    "withdraw",  # DOC-CANCEL: отмена договора до подписи, причина обязательна
    # КЛИЕНТ-ЗАМЕЧАНИЯ: отказ клиента от продления (или возврат) записал сотрудник
    "record_client_decline",
    "record_client_restore",
]
TermActionCode = Literal["decline_renewal", "restore_renewal", "renew", "send_new_edition"]
TermState = Literal["open", "renews", "ends", "expired"]
TemplateActionCode = Literal["sign_ours", "request_deviation", "decide_deviation"]
DeviationState = Literal["none", "requested", "approved", "rejected"]
ContractPathStepKey = Literal["assembled", "our_signature", "in_cabinet", "signed_both"]
ContractPathStepState = Literal["done", "current", "next"]
ContractActionCode = Literal[
    "send_to_client",
    "client_agreed",
    "reject",
    "revise",
    "mark_issued",
    "attach_scan",
    "mark_signed",
    "withdraw",  # DOC-CANCEL: «Отменить договор»
]
RemarkActionCode = Literal["vote", "decide"]
RemarkKind = Literal["changed", "added", "removed"]
ActAction = Literal["issue", "return", "reissue", "cancel", "send"]
ActActionCode = Literal["attach_scan", "mark_accepted", "return", "reissue", "cancel"]
DeliveryLineAction = Literal["accept", "claim", "settle"]
ActBlocker = Literal["no_invoice", "act_exists", "forbidden", "not_delivered"]
# WAY-3: что сделать прежде, чем доставка отмечена
DeliveryWait = Literal[
    "invoice", "reserve", "order", "send_order", "confirm", "receipt", "shipment", "mark"
]
DeliveryAction = Literal["in_transit", "delivered"]
JournalDocument = Literal["contract", "act", "invoice", "quote", "project"]
FileKind = Literal["contract", "invoice", "act"]
FileVariant = Literal["pdf", "scan", "docx", "remark"]


class DocumentClientLink(BaseModel):
    """Ссылка получателя на договор, счёт или акт в Кабинете (ДК-3б): адрес замаскирован ERP."""

    recipient_hint: str
    sent_at: dt.datetime
    first_opened_at: dt.datetime | None
    last_opened_at: dt.datetime | None
    expires_at: dt.datetime
    state: Literal["active", "revoked", "expired", "superseded"]
    delivery_failure: str | None = None
    #: WAY-OUT-3: ссылка погашена, и получателю документ ещё не отправляли снова
    resend_due: bool = False


class DocumentClientLinks(BaseModel):
    """Ссылки документа проекта; «Отозвать» — пока есть живая ссылка и право отправлять документ."""

    links: list[DocumentClientLink]
    can_revoke: bool
    #: WAY-OUT: можно выпустить новую ссылку — сейчас или после следующего шага документа
    new_link_possible: bool


class ProjectMoney(BaseModel):
    amount: str = Field(pattern=r"^-?\d+\.\d{2}$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class ProjectPerson(BaseModel):
    id: int
    name: str
    position: str | None = None  # WAY-1b: «кто может» — имя и должность
    assign: bool | None = (
        None  # WAY-1b: не держит право, а может его назначить (права не держит никто)
    )


class ProjectQuoteRef(BaseModel):
    id: int
    number: str
    status: Literal["accepted"]
    version: int


class ProjectSigningIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["contract", "invoice", "act"]
    document_id: int
    # OBL-1b: кто подписывает, из списка уполномоченных; держатель один — не нужен
    signer_crm_user_id: int | None = Field(default=None, ge=1, le=2**31 - 1)


class ProjectSigner(BaseModel):
    """OBL-1b: уполномоченный подписать; без учётной записи — подписывает вне системы."""

    crm_user_id: int | None
    erp_person_id: int | None
    full_name: str
    position: str | None
    signs_off_system: bool
    #: SIGN-DEPUTY-3: replaced by whom and until when; the right stays theirs
    replaced_by: str | None = None
    replaced_until: dt.date | None = None
    #: may not sign this contract: put a visa for the replaced person
    signature_bar: SignatureBar | None = None


class ProjectSigners(BaseModel):
    items: list[ProjectSigner]


class ProjectPaperOriginal(BaseModel):
    """OBL-1: что внесено на бумаге; `visas_skipped` — визы не собирались."""

    signer_name: str
    signer_position: str
    signer_without_account: bool
    signed_on: dt.date | None
    recorded_by: str
    recorded_at: dt.datetime | None
    visas_skipped: bool


# One ERP check (`contract_flow.send_blocker`): route visas (Х-1) and template rules (ДОК-10).
SendBlockerCode = Literal[
    "visas_not_requested",
    "visas_declined",
    "visas_pending",
    "visas_returned",
    "no_visa_holder",
    "CONTRACT_DEVIATION_PENDING",
    "CONTRACT_NEEDS_OUR_SIGNATURE",
]


class ProjectContractRef(BaseModel):
    id: int
    number: str
    status: ContractWord
    sent_to_client: bool
    # Х-1/ДОК-10: why the unsent project cannot go to the client; older ERP omits it.
    send_blocker_code: SendBlockerCode | None = None
    # ДОГОВОР-ПОДПИСЬ: шаг пути подписи нашей стороны (считает ERP из запроса и его виз):
    # `visas` — визы собираются, `on_signature` — визы собраны, ждём подписи,
    # `signed` — подписал; `None` — черновик или старый ERP.
    signing_state: Literal["visas", "on_signature", "signed"] | None = None
    # КОНТРАКТ-РОЛИ: наша подпись стоит; до неё «Отметить подписанным» не предлагается (ERP: 409).
    signed_by_us: bool = False
    # SIGN-ORDER-2: the client has had their say and the next step is ours
    our_turn: Literal["answer_remarks", "new_edition"] | None = None
    our_turn_mine: bool | None = None  # project list: the client's remarks await this employee


class ProjectInvoiceRef(BaseModel):
    id: int
    number: str
    status: InvoiceWord
    count: int


class ProjectActRef(BaseModel):
    id: int
    number: str
    status: ActWord
    # ERP before СЦ-8 P6 does not send it in list rows; no scan is the safe reading.
    has_scan: bool = False
    # Акт передан клиенту из окна «Отправка». ERP до OUT-C не присылает — считаем переданным.
    sent_to_client: bool = True


class ProjectDocuments(BaseModel):
    quote: ProjectQuoteRef | None
    contract: ProjectContractRef | None
    invoice: ProjectInvoiceRef | None
    act: ProjectActRef | None


class ProjectRow(TestTagged):
    number: str
    request_number: str
    title: str
    client_name: str
    step: ProjectStage
    client_status: ClientStatus
    total: ProjectMoney | None
    due_date: dt.date | None
    manager: ProjectPerson | None
    responsible: ProjectPerson | None
    documents: ProjectDocuments
    problems: list[ProjectProblem]
    created_at: dt.datetime
    #: Компания клиента в ERP и наш путь её логотипа (ЕД-3): строка реестра рисует `CompanyCell`
    client_id: int | None = None
    client_logo_url: str | None = None


class ProjectPage(BaseModel):
    items: list[ProjectRow]
    total: int
    offset: int
    limit: int


OnBehalfChannel = Literal["phone", "email", "messenger", "in_person", "paper"]


class OnBehalfNote(BaseModel):
    """Действие контрагента записал сотрудник (A1, A2 волны 18a): канал и лицо клиента."""

    channel: OnBehalfChannel
    counterparty_person: str


class ProjectJournalEntry(BaseModel):
    at: dt.datetime
    code: str
    text: str
    actor_name: str | None
    document: JournalDocument | None
    number: str | None
    reason: str
    subject: str | None = None
    on_behalf: OnBehalfNote | None = None


class ProjectQuote(ProjectQuoteRef):
    outgoing_number: str | None
    valid_until: dt.date | None
    total_excl_vat: ProjectMoney | None = None


class ContractPathStep(BaseModel):
    key: ContractPathStepKey
    state: ContractPathStepState
    at: dt.datetime | None = None


class ProjectContractTemplate(BaseModel):
    """Договор по утверждённому шаблону (ДОК-10): имя и редакция, отступление, путь по фактам."""

    id: int | None
    name: str
    edition: int
    deviation: DeviationState
    deviation_text: str
    visas_required: bool
    #: SIGN-DEPUTY-3: why «Sign for the company» waits now; empty — it does not
    sign_ours_blocked: str = ""
    steps: list[ContractPathStep]
    actions: list[TemplateActionCode]


class ClientOnBehalfSource(BaseModel):
    """КЛИЕНТ-ЗАМЕЧАНИЯ: «со слов клиента»: канал, кто у клиента, когда, кто записал."""

    source: OnBehalfChannel
    person: str
    occurred_on: dt.date | None
    recorded_by: str | None


class ProjectContractTerm(BaseModel):
    """Срок подписанного договора (ДС-1): считает ERP при подписании; вручную не вводится."""

    state: TermState
    rule: str
    renewal: str
    valid_from: dt.date
    valid_until: dt.date | None
    last_notice_date: dt.date | None
    notice_days: int
    renewals_count: int
    foreign: bool
    declined_by: Literal["company", "client"] | None
    declined_at: dt.datetime | None
    # КЛИЕНТ-ЗАМЕЧАНИЯ: отказ клиента записал сотрудник со слов; `None` — из Кабинета или отказа нет
    declined_on_behalf: ClientOnBehalfSource | None = None
    record_actions: list[Literal["record_client_decline", "record_client_restore"]] = []
    template_edition: int | None
    newer_edition: int | None
    confidentiality_years: int | None
    trade_secret_indefinite: bool
    actions: list[TermActionCode]


class ProjectContractSendBlocker(BaseModel):
    """Х-1: почему проект договора нельзя отправить клиенту (визы не собраны); считает ERP."""

    code: SendBlockerCode
    message: str
    missing: list[str]
    # The same visas as route permission codes (`approvals.visa_finance`): the web translates them.
    missing_permissions: list[str] = []
    remark: str
    settings_link: bool
    # WAY-1b: кто может назначить роль (правило выдачи); только при `no_visa_holder`
    who_can: list[RefusalPerson] | None = None

    @field_validator("who_can", mode="before")
    @classmethod
    def _names_only(cls, value: Any) -> Any:
        """Люди без имени (почта, «Сотрудник #N») не называются — тот же фильтр, что у отказов."""
        if not isinstance(value, list):
            return value
        return who_can_of([p for p in value if isinstance(p, dict)]) or []


class RemarkSegment(BaseModel):
    op: Literal["equal", "del", "ins"]
    text: str


class RemarkItem(BaseModel):
    point: str
    kind: RemarkKind
    ours: str
    theirs: str
    segments: list[RemarkSegment]


class RemarkSummary(BaseModel):
    changed: list[str]
    added: list[str]
    removed: list[str]
    total: int
    more: int = 0
    comparable: bool


class RemarkVote(BaseModel):
    user: ProjectPerson
    agree: bool
    comment: str
    at: dt.datetime


class ProjectContractRemark(BaseModel):
    """ДП-1: замечания контрагента на согласовании: разбор, ответы, права сотрудника; считает ERP"""

    id: int
    edition: int
    received_at: dt.datetime
    author_name: str
    comment: str
    file_name: str
    has_file: bool
    summary: RemarkSummary
    items: list[RemarkItem]
    votes: list[RemarkVote]
    awaiting: list[ProjectPerson]
    deciders: list[ProjectPerson]
    dispute: bool
    actions: list[RemarkActionCode]
    # КЛИЕНТ-ЗАМЕЧАНИЯ: замечания записал сотрудник со слов клиента; `None` — из Кабинета
    on_behalf: ClientOnBehalfSource | None = None


class ProjectContractExtraTerms(BaseModel):
    """CONTRACT-TERMS-1: дополнительные условия редакции (ERP, тот же механизм, что отступление)."""

    deviation: DeviationState
    text: str
    current: str
    approved: bool = False
    printed: bool = True
    allowed: bool
    needed: bool
    deciders: list[ProjectPerson] = []
    actions: list[Literal["request_deviation", "decide_deviation"]] = []


class ProjectContract(ProjectContractRef):
    @model_validator(mode="before")
    @classmethod
    def _merge_signing_actions(cls, data: Any) -> Any:
        """ДП-1: ERP отдаёт `mark_signed` отдельным списком; SPA видит один список действий."""
        if isinstance(data, dict) and "signing_actions" in data:
            data = {**data}
            data["actions"] = [*data.get("actions", []), *data.pop("signing_actions")]
        if (
            isinstance(data, dict) and "cancel_actions" in data
        ):  # DOC-CANCEL: так же — отдельный список ERP
            data = {**data}
            data["actions"] = [*data.get("actions", []), *data.pop("cancel_actions")]
        return data

    template: ProjectContractTemplate | None = None
    term: ProjectContractTerm | None = None
    remark: ProjectContractRemark | None = None
    # SIGN-ORDER-2: принятая редакция клиента, по которой готовится новая
    agreed_remark: ProjectContractRemark | None = None
    extra_terms: ProjectContractExtraTerms | None = None
    returned: bool = False
    # КЛИЕНТ-ЗАМЕЧАНИЯ: `record_remark` — «Записать замечания клиента»
    record_actions: list[Literal["record_remark"]] = []
    # OBL-1: `record_original` — «Внести подписанный оригинал»; `paper_original` — что уже внесено
    original_actions: list[Literal["record_original"]] = []
    can_request_signing: bool = True  # старый ERP — как раньше: кнопка есть
    signing_refusal: str = ""
    paper_original: ProjectPaperOriginal | None = None
    total: ProjectMoney | None
    created_at: dt.datetime
    client_agreed_at: dt.datetime | None
    signed_at: dt.datetime | None
    has_pdf: bool
    has_scan: bool
    actions: list[ContractActionCode]
    # ERP до Х-1 поля не присылает: нет причины — действие решают `actions`.
    send_blocker: ProjectContractSendBlocker | None = None
    # Кто подписал от компании (имя из EDS) при `signing_state=signed`; иначе пусто.
    signing_signer: str = ""
    # Когда подписала наша сторона (при `signing_state=signed`); иначе `None`.
    signing_signed_at: dt.datetime | None = None
    # БЕЗ-КАНАЛА-1: договор отправлен — дошёл ли он до клиента (есть адрес);
    # `False` — клиенту ничего не ушло; `None` — не отправлялся или старый ERP.
    client_reachable: bool | None = None
    # OUT-D: договор у клиента — можно отправить повторно; последнее сообщение кому-то не дошло
    can_resend: bool = False
    not_delivered: bool = False
    history: list[ProjectJournalEntry]


class ProjectInvoice(BaseModel):
    id: int
    number: str
    status: InvoiceWord
    total: ProjectMoney | None
    paid: ProjectMoney | None
    balance_due: ProjectMoney | None
    issued_at: dt.date | None
    due_date: dt.date | None
    has_pdf: bool
    sent_to_client: bool
    sent_to_client_on: dt.date | None
    not_delivered: bool = False
    mail: LetterMail | None = None  # SEND-TRUE-2
    actions: list[Literal["cancel"]] = Field(default_factory=list)  # DOC-CANCEL; старый ERP — пусто
    can_send: bool = False  # WAY-TAILS-1: the ERP answer; an older ERP — no button
    can_request_signing: bool = True  # старый ERP — как раньше: кнопка есть
    signing_refusal: str = ""


class ProjectCancelledDocument(BaseModel):
    """DOC-CANCEL: отменённый счёт или акт — строка «зачёркнуто, Отменён» с причиной из журнала."""

    id: int
    number: str
    status: Literal["cancelled"]
    total: ProjectMoney | None = None
    cancelled_at: dt.datetime | None = None
    reason: str = ""


class ProjectAct(ProjectActRef):
    @model_validator(mode="before")
    @classmethod
    def _merge_cancel_actions(cls, data: Any) -> Any:
        """DOC-CANCEL: ERP отдаёт `cancel` отдельным списком; SPA видит один список действий."""
        if isinstance(data, dict) and "cancel_actions" in data:
            data = {**data}
            data["actions"] = [*data.get("actions", []), *data.pop("cancel_actions")]
        return data

    total: ProjectMoney | None
    issued_at: dt.date | None
    signed_at: dt.datetime | None
    rejection_reason: str | None
    has_pdf: bool
    sent_to_client: bool
    sent_to_client_on: dt.date | None
    not_delivered: bool = False
    mail: LetterMail | None = None  # SEND-TRUE-2
    can_send: bool
    can_request_signing: bool = True  # старый ERP — как раньше: кнопка есть
    signing_refusal: str = ""
    actions: list[ActActionCode]
    history: list[ProjectJournalEntry]


class ProjectFulfillment(BaseModel):
    status: str | None
    status_name: str | None
    expected_delivery_date: dt.date | None
    shipped_at: dt.datetime | None
    delivered_at: dt.datetime | None
    accepted_at: dt.datetime | None
    tracking_number: str | None
    carrier: str | None
    actions: list[DeliveryAction]
    goods_not_shipped: bool = False
    proof_name: str | None
    proof_url: str | None


class RawFulfillment(BaseModel):
    """Исполнение из ответа ERP: отметки доставки считает ERP; id вложения наружу не уходит."""

    model_config = ConfigDict(extra="ignore")

    status: str | None
    status_name: str | None
    expected_delivery_date: dt.date | None
    shipped_at: dt.datetime | None
    delivered_at: dt.datetime | None
    accepted_at: dt.datetime | None
    tracking_number: str | None
    carrier: str | None
    actions: list[DeliveryAction] = Field(default_factory=list)
    goods_not_shipped: bool = False
    proof_attachment_id: int | None = None
    proof_name: str | None = None


class ProjectDeliveryLineRecord(BaseModel):
    """Кто записал решение клиента по строке и откуда оно; итог претензии (КЛИЕНТ-ЗА-2)."""

    kind: str
    recorded_by_name: str
    channel: str
    counterparty_person: str
    occurred_on: dt.date | None
    evidence_name: str
    claim: str
    #: CLAIM-LATE-2: когда подана претензия; `kind` пуст — подал сам клиент в Кабинете.
    claimed_at: dt.datetime | None = None
    resolution: str
    resolution_note: str
    settled_by_name: str


class ProjectDeliveryLine(BaseModel):
    line_no: int
    title: str
    quantity: float | None
    shipped_quantity: float | None = None
    unit: str
    status: str
    eta: dt.date | None
    shipped_at: dt.datetime | None
    tracking: str
    actions: list[DeliveryLineAction] = Field(default_factory=list)
    client_record: ProjectDeliveryLineRecord | None = None


AwaitingStep = Literal[
    "request_signing",
    "visas",
    "sign",
    "sign_ours",
    "deviation",
    "send_to_client",
    "client",
    "mark_signed",
    "answer_remarks",
    "new_edition",
]


class ProjectAwaiting(BaseModel):
    """КОНТРАКТ-РОЛИ: чего ждёт сделка по договору и кто может сделать шаг (имена считает ERP)."""

    waits_for: AwaitingStep
    who: list[ProjectPerson] = Field(default_factory=list)
    #: SIGN-NEXT-1: the signing route this viewer may decide on now; else `None`.
    signing_approval_id: str | None = None
    #: SIGN-NEXT-1: what the open signing route waits for (by EDS): a visa or the signature.
    signing_step: Literal["visa", "sign"] | None = None
    #: SIGN-NEXT-1: the route's people while `who` and the line are about somebody else.
    signing_who: list[ProjectPerson] = Field(default_factory=list)
    #: SIGN-DEPUTY-1: who puts the awaited visa for an absent one of the route's people.
    deputies: list[ProjectPerson] = Field(default_factory=list)
    #: SIGN-DEPUTY-2: the awaited signature is the replaced signer's alone.
    block: SigningBlock | None = None
    #: SIGN-DEPUTY-3: the awaited signer may not sign this document.
    signature_bar: SignatureBar | None = None


class ProjectDeputyVisa(BaseModel):
    """SIGN-DEPUTY-1: a visa a deputy put for an absent holder."""

    visa: Literal["finance", "legal"]
    by: ProjectPerson
    on_behalf_of: ProjectPerson


class ProjectWhoCan(BaseModel):
    """Кто может действие, недоступное этому сотруднику (право роли в ERP): имена у кнопки."""

    request_signing: list[ProjectPerson] = Field(default_factory=list)
    mark_signed: list[ProjectPerson] = Field(default_factory=list)
    issue_act: list[ProjectPerson] = Field(default_factory=list)
    create_invoice: list[ProjectPerson] = Field(default_factory=list)  # WAY-1b
    # SUPPLY-STUCK: отметки доставки (`fulfillment.manage`), заказ недостающего (`supply.manage`)
    mark_delivery: list[ProjectPerson] = Field(default_factory=list)
    supply: list[ProjectPerson] = Field(default_factory=list)


class ProjectMissingItem(BaseModel):
    """SUPPLY-STUCK: позиция без склада, резерва и заказа; `actions` — что может этот сотрудник."""

    item_id: int
    title: str
    quantity: float
    unit: str = ""
    actions: list[Literal["order"]] = Field(default_factory=list)


class ProjectCard(ProjectRow):
    quote: ProjectQuote | None
    contract: ProjectContract | None
    awaiting: ProjectAwaiting | None = None
    #: SIGN-DEPUTY-3: why the viewer may not be named as the signer of the contract
    signer_bar: SignatureBar | None = None
    #: SIGN-DEPUTY-1: visas of this edition that a deputy put («виза: <deputy> за <holder>»).
    deputy_visas: list[ProjectDeputyVisa] = Field(default_factory=list)
    who_can: ProjectWhoCan = Field(default_factory=ProjectWhoCan)
    # OUT-A2: «Клиент получит: …» до нажатия — решение ERP по каждому действию карточки
    client_receives: ProjectClientReceives = Field(default_factory=ProjectClientReceives)
    can_create_contract: bool
    invoices: list[ProjectInvoice]
    # DOC-CANCEL: отменённые документы остаются строкой «Отменён»; «Выставить счёт» — по праву
    cancelled_invoices: list[ProjectCancelledDocument] = Field(default_factory=list)
    cancelled_acts: list[ProjectCancelledDocument] = Field(default_factory=list)
    can_create_invoice: bool = False
    act: ProjectAct | None
    act_blocker: ActBlocker | None
    fulfillment: ProjectFulfillment | None
    can_mark_delivery: bool = False
    delivery_wait: DeliveryWait | None = None
    delivery_can_act: bool = False
    delivery_order: str | None = None
    delivery_needs_contract: bool = False
    # SHIP-NEXT-2: что остаётся после доставки; None — ждать нечего (решает ERP)
    delivery_closing: Literal["acceptance", "claim"] | None = None
    # SHIP-NEXT-1: отметка, которую ждёт отгруженный проект, и трек-номера всех отгрузок
    delivery_mark: DeliveryAction | None = None
    shipment_trackings: list[str] = Field(default_factory=list)
    missing_items: list[ProjectMissingItem] = Field(default_factory=list)
    delivery_lines: list[ProjectDeliveryLine]
    journal: list[ProjectJournalEntry]
    do_not_work: DoNotWork | None = None  # Х-8: полоса «С компанией не работаем»


# --- тела действий ----------------------------------------------------------------------------


class ContractActionIn(BaseModel):
    """Действие по договору. `reason` обязательна для `reject`, канал и лицо клиента — для
    `client_agreed` (A2): пустые BFF отклоняет (422)."""

    model_config = ConfigDict(extra="forbid")

    action: ContractAction
    reason: str | None = Field(default=None, max_length=1000)
    note: str | None = Field(default=None, max_length=500)
    channel: OnBehalfChannel | None = None
    counterparty_person: str | None = Field(default=None, max_length=200)
    text: str | None = Field(default=None, max_length=4000, description="Отступление от шаблона")
    approve: bool | None = Field(default=None, description="Решение по отступлению")
    agreement_number: str | None = Field(
        default=None, max_length=64, description="Номер доп. соглашения (renew)"
    )
    occurred_on: dt.date | None = Field(
        default=None, description="Когда клиент сообщил (`record_client_*`)"
    )
    signer_crm_user_id: int | None = Field(default=None, ge=1, le=2**31 - 1)
    signer_person_id: int | None = Field(default=None, ge=1, le=2**31 - 1)
    send_token: str | None = Field(
        default=None,
        min_length=8,
        max_length=200,
        description=(
            "Подпись окна «Отправка» (`GET /projects/{ref}/contract/send-window`); "
            "нужна для `send_to_client`"
        ),
    )

    @model_validator(mode="after")
    def _reason_for_reject(self) -> "ContractActionIn":
        # OUTBOX: токен окна проверяет ERP: сначала права (403 с «кто может»), затем окно (409)
        if self.action == "sign_ours":  # OBL-1: подписанта называет нажавший, ровно один
            if (self.signer_crm_user_id is None) == (self.signer_person_id is None):
                raise ValueError("signer")
        elif self.signer_crm_user_id is not None or self.signer_person_id is not None:
            raise ValueError("signer")
        if self.action in ("record_client_decline", "record_client_restore"):
            if self.channel is None:
                raise ValueError("channel")
            if not (self.counterparty_person or "").strip():
                raise ValueError("counterparty_person")
            if self.occurred_on is None:
                raise ValueError("occurred_on")
        if self.action == "request_deviation" and not (self.text or "").strip():
            raise ValueError("text")
        if self.action in ("remark_vote", "remark_decide") and self.approve is None:
            raise ValueError("approve")
        if self.action == "mark_signed" and not (self.note or "").strip():
            raise ValueError("note")
        if self.action == "decide_deviation" and self.approve is None:
            raise ValueError("approve")
        if self.action in ("reject", "withdraw") and not (self.reason or "").strip():
            raise ValueError("reason")
        if self.action == "client_agreed":
            if self.channel is None:
                raise ValueError("channel")
            if not (self.counterparty_person or "").strip():
                raise ValueError("counterparty_person")
        return self


class ContractRemarksRecordIn(BaseModel):
    """«Записать замечания клиента» (КЛИЕНТ-ЗАМЕЧАНИЯ): канал, кто у клиента, дата, слова."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    channel: OnBehalfChannel
    counterparty_person: str = Field(min_length=1, max_length=200)
    occurred_on: dt.date
    comment: str = Field(min_length=1, max_length=4000)


class ActActionIn(BaseModel):
    """Действие по акту. `reason` обязательна для `return`: возврат без причины не бывает."""

    model_config = ConfigDict(extra="forbid")

    action: ActAction
    reason: str | None = Field(default=None, max_length=1000)
    send_token: str | None = Field(default=None, min_length=8, max_length=200)

    @model_validator(mode="after")
    def _reason_for_return(self) -> "ActActionIn":
        if self.action in ("return", "cancel") and not (self.reason or "").strip():
            raise ValueError("reason")
        if self.action == "send" and self.send_token is None:
            raise ValueError("send_token")
        return self


class InvoiceCancelIn(BaseModel):
    """«Отменить счёт» (DOC-CANCEL): причина обязательна, она попадает в журнал проекта."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(max_length=1000)

    @model_validator(mode="after")
    def _reason_required(self) -> "InvoiceCancelIn":
        if not self.reason.strip():
            raise ValueError("reason")
        return self


class InvoiceCreateIn(BaseModel):
    """«Выставить счёт» вручную (DOC-CANCEL): сумма без НДС и назначение; НДС и номер — ERP."""

    model_config = ConfigDict(extra="forbid")

    amount: str = Field(pattern=r"^\d{1,12}(\.\d{1,2})?$")
    purpose: str = Field(max_length=500)
    due_days: int | None = Field(default=None, ge=1, le=365)

    @model_validator(mode="after")
    def _filled(self) -> "InvoiceCreateIn":
        if not self.purpose.strip():
            raise ValueError("purpose")
        if float(self.amount) <= 0:
            raise ValueError("amount")
        return self


class FileGenerating(BaseModel):
    detail: Literal["GENERATING"]
    retry_after: int


# --- ответ ERP ----------------------------------------------------------------------------------


class _Raw(BaseModel):
    model_config = ConfigDict(extra="ignore")


class RawRow(_Raw):
    deal_id: int
    number: str = ""  # `Deal.number` из ERP (erp-internal 1.8.0); BFF номер не составляет
    request_number: str = (
        ""  # номер заявки из ERP (остаётся у проекта); пусто — старый ERP, тогда номер сделки
    )
    title: str = ""
    company_id: int | None = None
    company_name: str = ""
    is_test: bool = False
    created_at: dt.datetime
    step: ProjectStage
    client_status: ClientStatus
    total: ProjectMoney | None = None
    manager: ProjectPerson | None = None
    responsible: ProjectPerson | None = None
    due_date: dt.date | None = None
    documents: ProjectDocuments
    problems: list[ProjectProblem] = Field(default_factory=list)
    act_blocker: ActBlocker | None = None  # без учёта прав (ERP: no_invoice, act_exists, forbidden)
    act_needs_delivery: bool = False  # ERP: акт иначе можно, но товар не доставлен (СЦ-9)

    @model_validator(mode="after")
    def _derive_contract_preparing(self) -> Self:
        """«Согласуйте редакцию договора» — только пока проект договора у клиента.

        Факт — `sent_to_client` и слово не «отклонён». Нет договора, он не отправлен или отклонён:
        клиенту согласовывать нечего, редакцию готовит продавец, слово ERP `contract_review` тут
        неправда (СЦ-8). Слово в ERP не меняем: enum erp-internal уже ≥ 1.0.
        """
        contract = self.documents.contract
        if self.client_status == "contract_review" and (
            contract is None or not contract.sent_to_client or contract.status == "rejected"
        ):
            self.client_status = "contract_preparing"
        return self

    @model_validator(mode="after")
    def _derive_not_delivered(self) -> Self:
        """BFF-блокер `not_delivered` выводится из флага ERP: счёт есть, акта нет, доставки нет."""
        if self.act_blocker is None and self.act_needs_delivery:
            self.act_blocker = "not_delivered"
        return self


class RawPage(_Raw):
    count: int
    results: list[RawRow]


class RawDocumentClientLinks(BaseModel):
    """Ответ ERP `…/client-links/`: лишнего наружу не отдаём (id ссылки не нужен)."""

    model_config = ConfigDict(extra="ignore")

    links: list[DocumentClientLink] = Field(default_factory=list)
    can_revoke: bool = False
    new_link_possible: bool = False


class RawCard(RawRow):
    quote: ProjectQuote | None = None
    contract: ProjectContract | None = None
    awaiting: ProjectAwaiting | None = None
    who_can: ProjectWhoCan = Field(default_factory=ProjectWhoCan)
    client_receives: ProjectClientReceives = Field(default_factory=ProjectClientReceives)
    can_create_contract: bool = False
    invoices: list[ProjectInvoice] = Field(default_factory=list)
    cancelled_invoices: list[ProjectCancelledDocument] = Field(default_factory=list)
    cancelled_acts: list[ProjectCancelledDocument] = Field(default_factory=list)
    can_create_invoice: bool = False
    act: ProjectAct | None = None
    fulfillment: RawFulfillment | None = None
    can_mark_delivery: bool = False
    delivery_wait: DeliveryWait | None = None
    delivery_can_act: bool = False
    delivery_order: str | None = None
    delivery_needs_contract: bool = False
    # SHIP-NEXT-2: что остаётся после доставки; None — ждать нечего (решает ERP)
    delivery_closing: Literal["acceptance", "claim"] | None = None
    # SHIP-NEXT-1: отметка, которую ждёт отгруженный проект, и трек-номера всех отгрузок
    delivery_mark: DeliveryAction | None = None
    shipment_trackings: list[str] = Field(default_factory=list)
    missing_items: list[ProjectMissingItem] = Field(default_factory=list)
    delivery_lines: list[ProjectDeliveryLine] = Field(default_factory=list)
    journal: list[ProjectJournalEntry] = Field(default_factory=list)
    do_not_work: DoNotWork | None = None  # Х-8: отметка компании проекта


def parse[T: BaseModel](model: type[T], body: Any, what: str) -> T:
    """Ответ ERP по модели; не по форме — 503 (ERP отвечает не так, как обещает контракт)."""
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise backend_unavailable("erp", f"bad_response:{what}") from exc
