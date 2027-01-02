"""Расчёт по заявке: схемы `Calc*` из packages/contracts/openapi/platform-bff.yaml (0.24.0, D2-1) и
перевод ответов ERP (`/api/v1/calc/*`, `crm.services.calculation`) в ответ Платформы.

BFF не решает: зону строки, визы, «Расчёт готов» и права решает ERP. Здесь — номер ЗВ и шаг пути (до
ERP-09 номер составляет BFF, `app.feeds.numbers`), вырезание полей с ограничением по каталогу
(`platform-rbac.yaml` `restricted_fields`): себестоимость, закупка и наценка по строкам и порог
маржи — `cost_margin`; итоги закупки и наценки — `cost_margin` или `totals_only`; цены предложений
поставщиков — `supplier_prices`.
"""

import datetime as dt
import uuid
from collections.abc import Collection, Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.calc_guards import Builder, ZoneHolder
from app.deps import guard_passes
from app.feeds.models import StepCode
from app.feeds.numbers import deal_number, deal_step, deal_title
from app.feeds.text import segment
from app.refusal import RefusalPerson
from app.schemas_eds_documents import QuoteLifecycle
from app.schemas_eds_imports import LegacyImportRef
from app.schemas_item_ref import ItemRef, item_ref
from app.schemas_request_files import RequestFile, parse_request_files

CalcState = Literal["not_started", "in_progress", "returned", "at_director", "rejected", "approved"]
VisaState = Literal["none", "waiting", "done"]
#: Заявка без расчёта ждёт клиента CRM, а не резолюции (IMP-2E)
CrmWait = Literal[
    "requested", "pending_confirmation", "conflict", "held", "unverified", "no_contact"
]
Zone = Literal["goods", "services", "payment_terms"]
LineZone = Literal["goods", "services"]
LineKind = Literal["goods", "goods_to_order", "service"]
Group = Literal["stock", "supply", "engineer"]
RejectedBy = Literal["client", "director"]
Blocker = Literal["not_started", "not_in_calculation", "not_draft", "no_lines", "visas_missing"]

DECIMAL = r"^-?[0-9]+(\.[0-9]+)?$"
DIGITS = r"^[0-9]+$"

# --- ответ BFF ---------------------------------------------------------------------------------


class CalcVisaIndicators(BaseModel):
    stock: VisaState
    supply: VisaState
    engineer: VisaState


class CalcAssignee(BaseModel):
    zone: Zone
    name: str | None


class CalcRequestRow(BaseModel):
    number: str
    #: Номер заявки RQ-… (у проекта и закрытой сделки `number` уже PRJ-…): столбец «Номер заявки»
    request_number: str | None = None
    title: str
    client: str | None
    step: StepCode
    state: CalcState
    #: null — заявка ещё без задания расчёта (ждёт резолюции директора)
    due: dt.date | None
    letter_number: str
    lines: int
    visas: CalcVisaIndicators
    responsible: str | None
    assignees: list[CalcAssignee]
    path: str
    #: ЗАЯВ-1: клиент CRM компании заявки — «Создать по образцу» открывает форму на нём
    crm_client_id: int | None = None
    #: IMP-2E: заявка без расчёта ждёт клиента CRM, а не резолюции — шаг; null — ждёт резолюции
    crm_wait: CrmWait | None = None
    #: ТЕСТ-2: заявка тестовой компании (метка «Тестовая»); поле есть только у таких заявок
    is_test: bool | None = None


class CalcRequestList(BaseModel):
    items: list[CalcRequestRow]
    #: ЗАЯВ-1: всего подходящих заявок (страницы реестра); без `state` не заполнено
    total: int | None = None


class CalcPerson(BaseModel):
    """Кто может: имя и должность, без почты и телефона."""

    name: str
    position: str | None = None
    assign: bool | None = None  # не держит право, а может его назначить (права не держит никто)


class CalcZoneState(BaseModel):
    """RESP-CALC: зона виз — кто ведёт (null — свободна), может ли сотрудник, кто может."""

    zone: Literal["goods", "services"]
    assignee: str | None
    free: bool
    can_act: bool
    who_can: list[CalcPerson]
    #: ZONE-EXEC-1: зона ждёт исполнителя; что с этим может сделать сотрудник — решает ERP
    awaits_executor: bool = False
    can_take: bool = False
    can_assign: bool = False


class CalcZoneExecutorIn(BaseModel):
    """«Взять расчёт» (без `executor`) или «Назначить исполнителя»."""

    model_config = ConfigDict(extra="forbid")

    executor: Annotated[int | None, Field(ge=1, le=2**31 - 1)] = None


class CalcZoneCandidate(BaseModel):
    id: int
    name: str


class CalcZoneCandidateList(BaseModel):
    items: list[CalcZoneCandidate]


class CalcTask(BaseModel):
    letter_number: str
    letter_subject: str
    resolution_text: str
    decided_at: dt.datetime
    decided_by: str | None
    due: dt.date
    min_margin_pct: str | None = None
    assignees: list[CalcAssignee]
    zones: list[CalcZoneState] = []


class CalcRequestItem(BaseModel):
    """Строка заявки как написана: карточка заявки без расчёта показывает её."""

    text: str
    quantity: Annotated[str | None, Field(pattern=r"^[0-9]+(\.[0-9]+)?$")] = None
    unit: str = ""


class CalcRequestText(BaseModel):
    text: str
    lines: int
    items: list[CalcRequestItem] = []
    files: list[RequestFile] = []
    # РЕЗ-1: расчёт без резолюции ждёт файл письма клиента — «файл заявки загружается»
    files_pending: bool = False
    #: ЗАЯВ-1: клиент CRM компании заявки — «Создать по образцу» открывает форму на нём
    crm_client_id: int | None = None


class CalcTerms(BaseModel):
    """Условия КП (FR-16): то, что клиент увидит в КП, PDF и кабинете."""

    payment_terms: str | None
    valid_until: dt.date | None
    delivery_days: int | None
    delivery_days_lines: int
    delivery_note: str | None
    #: Сопроводительный текст КП по языкам (вид «КП» службы шаблонов) и языки, где его правили
    cover_text: dict[Literal["ru", "uz", "en"], str] = Field(default_factory=dict)
    cover_text_edited: list[Literal["ru", "uz", "en"]] = Field(default_factory=list)


class CalcQuote(BaseModel):
    number: str | None
    version: int
    state: CalcState
    # Состояние одобренного КП после отправки — то же слово, что в реестре и карточке КП EDS
    quote_state: QuoteLifecycle | None = None
    director_comment: str | None
    # D26G-3: кто отклонил КП (клиент или директор) и почему; «Новая версия КП» и «Отказ по
    # заявке» — `can_revise`.
    rejected_by: RejectedBy | None = None
    reject_reason: str | None = None
    can_revise: bool = False
    #: RESP-CALC: права нет — кто может «Новая версия КП» (имя и должность)
    who_can_revise: list[CalcPerson] = []
    #: REVISE-BEFORE-SEND: КП одобрено и не отправлено — «Исправить» (`POST /calc/{number}/revise`)
    can_revise_before_send: bool = False
    vat_rate: str
    terms: CalcTerms | None = None


class CalcStock(BaseModel):
    on_hand: float | None
    free: float | None = None
    cell: str | None
    reserved: float | None


class CalcSupplier(BaseModel):
    name: str
    lead_days: int | None
    min_order_qty: int
    price_valid_until: dt.date | None
    offer_price: str | None = None
    offer_currency: str | None = None


class CalcPartnerOption(BaseModel):
    """РАСЧ-1: действующая цена партнёра в валюте строки (после перевода по курсу)."""

    offer_id: str
    supplier: str
    price: str
    currency: str
    price_date: dt.date
    valid_until: dt.date | None
    freshness: Literal["ok", "expiring", "stale"]
    chosen: bool
    fit_reason: Literal[
        "FUTURE_START",
        "EXPIRES_BEFORE_QUOTE",
        "BELOW_MOQ",
        "NOT_ENOUGH_STOCK",
        "BASIS_MISMATCH",
        None,
    ] = None


class CalcPartnerExpired(BaseModel):
    supplier: str
    valid_until: dt.date


class CalcPartnerPrice(BaseModel):
    source: CalcPartnerOption | None
    options: list[CalcPartnerOption]
    expired: CalcPartnerExpired | None
    can_request: bool


class CalcLineVisa(BaseModel):
    by: str
    at: dt.datetime


class CalcMismatch(BaseModel):
    """СОПОСТ-1: единица и у клиента, и в карточке, числа разные (предупреждение, не запрет)."""

    unit: str
    asked: str
    card: str


class CalcCatalogHint(BaseModel):
    """Похожая карточка каталога (СЦ-10): строка ждёт «Выбрать» или «Новая позиция»."""

    id: str
    name: str
    mismatch: list[CalcMismatch] = []


class CalcLine(BaseModel):
    id: str
    name: str
    article: str
    product_id: str | None
    product_name: str | None
    product_draft: bool = False
    catalog_hint: CalcCatalogHint | None = None
    #: СОПОСТ-1: слова клиента и карточка расходятся в числах с единицами
    match_mismatch: list[CalcMismatch] = []
    #: Позиция каталога строки (ЕД-4)
    item: ItemRef | None = None
    kind: LineKind
    zone: LineZone
    group: Group
    quantity: float
    unit: str
    unit_code: str | None = None
    stock: CalcStock
    supplier: CalcSupplier | None
    #: РАСЧ-1: источник закупки и выбор цены партнёра (`supplier_prices` или держатель зоны товаров)
    partner_price: CalcPartnerPrice | None = None
    lead_days: int | None
    purchase_price: str | None = None
    purchase_currency: str | None = None
    crew_rate: str | None
    crew_days: str | None
    cost: str | None = None
    #: РАСЧ-3 (2): расходы «в цене» на единицу и полная себестоимость — как `cost`
    allocated_cost: str | None = None
    full_cost: str | None = None
    client_price: str
    #: РАСЧ-3: как поставлена цена — `margin` (считается сама от маржи), `manual` (введена,
    #: не пересчитывается), `legacy` (строка до РАСЧ-3)
    price_mode: Literal["margin", "manual", "legacy"] = "legacy"
    #: РАСЧ-3: маржа строки «от маржи» (своя или целевая) и «вернуть N %» у ручной цены —
    #: только `cost_margin`
    margin_target_pct: str | None = None
    markup_pct: str | None = None
    margin_pct: str | None = None
    margin_below: bool | None = None
    visa: CalcLineVisa | None
    can_edit: bool


class CalcTotals(BaseModel):
    client: str
    purchase: str | None = None
    markup_pct: str | None = None
    margin_pct: str | None = None
    #: РАСЧ-3 (3): маржа сделки после всех расходов, по ней `margin_below`; `cost_margin`
    deal_margin_pct: str | None = None
    threshold_pct: str | None = None
    #: РАСЧ-3: целевая маржа и шаг округления цены из «Продажи» — только `cost_margin`
    target_pct: str | None = None
    rounding_step: str | None = None
    margin_below: bool | None = None
    vat_included: Literal[False] = False


class CalcVisaGroup(BaseModel):
    state: VisaState
    total: int
    signed: int
    by: list[str]


class CalcVisaGroups(BaseModel):
    stock: CalcVisaGroup
    supply: CalcVisaGroup
    engineer: CalcVisaGroup


class CalcReady(BaseModel):
    allowed: bool
    blocker: Blocker | None
    missing: int


class CalcClose(BaseModel):
    allowed: bool
    quote_sent: bool
    reason: str | None
    comment: str | None


WaitingStep = Literal["resolution", "calc", "quote_approval"]


class CalcWaitingHolder(BaseModel):
    crm_user_id: int
    name: str | None
    zone: Literal["goods", "services"]


class CalcWaiting(BaseModel):
    """«Сейчас ждём» (REQ-WAITING): шаг расчёта, который держит не ответственный заявки."""

    step: WaitingStep
    #: Исполнители зон без виз; на шагах `resolution` и `quote_approval` человека в ERP нет — пусто
    holders: list[CalcWaitingHolder]
    #: Зоны со строками без визы, у которых нет исполнителя
    missing_zones: list[Literal["goods", "services"]]
    since: dt.datetime | None
    last_reminded_at: dt.datetime | None
    #: Когда напомнить можно снова (не чаще раза в час на шаг); null — можно сейчас
    remind_available_at: dt.datetime | None
    remindable: bool
    #: Шаг без человека в ERP (`resolution`, `quote_approval`): кто его решает (WAY-OUT)
    who_can: list[RefusalPerson] | None = None
    #: WHO-CAN-TRUE-1: `who_can` пуст, но такой человек есть и по правилу не назван
    unnamed_holders: bool = False


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def to_waiting(raw: Any) -> CalcWaiting | None:
    return CalcWaiting.model_validate(raw) if isinstance(raw, dict) else None


class CalcRequestContact(BaseModel):
    """Контакт заявки (REQ-CONTACT): кто, удалён ли, компания для выбора и можно ли его менять."""

    id: str | None
    name: str | None
    is_archived: bool
    company_id: str | None
    can_change: bool


class CalcContactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_id: Annotated[str, Field(min_length=1, max_length=20, pattern=r"^\d+$")]


class CalcExecutor(BaseModel):
    """Исполнитель заявки — наш человек, чьи имя, телефон и почта печатаются в документах."""

    id: int
    name: str


class CalcExecutorOption(CalcExecutor):
    position: str | None = None
    #: Сейчас исполнитель заявки
    current: bool = False


class CalcExecutorOptionList(BaseModel):
    items: list[CalcExecutorOption]


class CalcExecutorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    executor: Annotated[int, Field(ge=1)]


class CalcRequestCard(BaseModel):
    """Карточка заявки для «Закрыть заявку» (ЛХ-2): с заданием расчёта и без него."""

    number: str
    #: Номер заявки (метка схемы нумерации); `number` — ключ карточки, у проекта это номер проекта
    request_number: str | None = None
    title: str
    client: str | None
    step: StepCode
    path: str
    has_task: bool
    request: CalcRequestText
    #: IMP-2E: заявка без задания расчёта ждёт клиента CRM (шаг); иначе null
    crm_wait: CrmWait | None = None
    close: CalcClose
    #: «Сейчас ждём»: кто держит шаг расчёта; null — ход за ответственным
    waiting: CalcWaiting | None = None
    #: REQ-CONTACT: контакт заявки; у заявки без компании — null
    contact: CalcRequestContact | None = None
    #: Исполнитель заявки; null — не назначен
    executor: CalcExecutor | None = None
    #: Заявку можно передать коллеге (открыта; ответственный или держатель зоны продаж)
    can_hand_over: bool = False


def to_request_card(raw: dict[str, Any]) -> CalcRequestCard:
    deal = raw["deal"]
    number = deal_number(deal)
    request_number = deal.get("request_number")
    return CalcRequestCard(
        number=number,
        request_number=request_number if isinstance(request_number, str) else None,
        title=deal_title(deal),
        client=deal.get("client_name"),
        step=deal_step(deal),
        path=calc_path(number),
        has_task=raw["has_task"] is True,
        request=CalcRequestText(
            text=raw["request"]["text"],
            lines=raw["request"]["lines"],
            items=[
                CalcRequestItem(
                    text=item["text"],
                    quantity=None if item.get("quantity") is None else str(item["quantity"]),
                    unit=item.get("unit") or "",
                )
                for item in raw["request"].get("items") or []
            ],
            files=parse_request_files(raw["request"].get("files")) or [],
            files_pending=raw["request"].get("files_pending") is True,
            crm_client_id=raw["request"].get("crm_client_id"),
        ),
        crm_wait=raw.get("crm_wait"),
        close=CalcClose(**raw["close"]),
        waiting=to_waiting(raw.get("waiting")),
        contact=_request_contact(raw.get("contact")),
        executor=CalcExecutor(**raw["executor"]) if raw.get("executor") else None,
        can_hand_over=raw.get("can_hand_over") is True,
    )


def _request_contact(raw: Any) -> CalcRequestContact | None:
    if not isinstance(raw, dict):
        return None
    company_id = raw.get("company_id")
    contact_id = raw.get("id")
    return CalcRequestContact(
        id=None if contact_id is None else str(contact_id),
        name=raw.get("name"),
        is_archived=raw.get("is_archived") is True,
        company_id=None if company_id is None else str(company_id),
        can_change=raw.get("can_change") is True,
    )


class CalcCloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, Field(min_length=1, max_length=50)]
    comment: Annotated[str, Field(max_length=2000)] = ""


class CalcCloseReasonName(BaseModel):
    ru: str
    uz: str
    en: str


class CalcCloseReason(BaseModel):
    code: str
    name: CalcCloseReasonName
    requires_comment: bool
    allowed_after_quote_sent: bool
    preselect_after_client_rejection: bool


class CalcCloseReasonList(BaseModel):
    items: list[CalcCloseReason]


class CalcRights(BaseModel):
    goods: bool
    services: bool
    build: bool
    cost: bool
    stock: bool = False


class CalcSheet(BaseModel):
    number: str
    #: Номер заявки RQ-… (после принятия КП `number` уже PRJ-…): подпись «Расчёт по заявке …»
    request_number: str | None = None
    title: str
    client: str | None
    step: StepCode
    path: str
    task: CalcTask
    request: CalcRequestText
    quote: CalcQuote | None
    lines: list[CalcLine]
    totals: CalcTotals
    visas: CalcVisaGroups
    ready: CalcReady
    close: CalcClose | None = None
    #: «Сейчас ждём»: кто держит шаг расчёта; null — ход за ответственным
    waiting: CalcWaiting | None = None
    rights: CalcRights


class CalcProposalLine(BaseModel):
    name: str
    quantity: float
    unit: str
    #: Код справочника единиц (СЦ-10); пусто — не узнан
    unit_code: str
    article: str
    note: str


class CalcParseJob(BaseModel):
    job_id: str
    #: Номер в реестре импортов (ИМП-1г-2); нет — регистрация не положена или не удалась
    registered_import: LegacyImportRef | None = None


class CalcParseResult(BaseModel):
    status: Literal["pending", "done", "failed"]
    lines: list[CalcProposalLine]
    recognized: int | None = None
    truncated: bool | None = None
    reason: str | None = None


class CalcCatalogItem(BaseModel):
    id: str
    name: str
    article: str
    kind: Literal["goods", "service"]
    on_hand: float
    supplier_name: str | None
    lead_days: int | None
    mismatch: list[CalcMismatch] = []


class CalcCatalogPage(BaseModel):
    items: list[CalcCatalogItem]


# --- запросы -----------------------------------------------------------------------------------

_STRICT = ConfigDict(extra="forbid")


class CalcLineIn(BaseModel):
    model_config = _STRICT

    name: str | None = Field(default=None, max_length=500)
    quantity: float | None = Field(default=None, gt=0, le=1_000_000, allow_inf_nan=False)
    unit: str | None = Field(default=None, max_length=32)
    unit_code: str | None = Field(default=None, max_length=16)
    kind: Literal["goods", "service"] | None = None
    product_id: str | None = Field(default=None, pattern=DIGITS, max_length=12)
    article: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=1000)


class CalcLinesIn(BaseModel):
    model_config = _STRICT

    lines: list[CalcLineIn] = Field(min_length=1, max_length=50)
    #: ИМП-1б-2: импорт реестра («Разобрать заявку»); по нему ERP публикует итог
    import_id: uuid.UUID | None = None


class CalcLinePatch(BaseModel):
    model_config = _STRICT

    name: str | None = Field(default=None, min_length=1, max_length=500)
    quantity: float | None = Field(default=None, gt=0, le=1_000_000, allow_inf_nan=False)
    unit: str | None = Field(default=None, max_length=32)
    unit_code: str | None = Field(default=None, min_length=1, max_length=16)
    lead_days: int | None = Field(default=None, ge=0, le=3650)
    purchase_price: str | None = Field(default=None, pattern=DECIMAL, max_length=20)
    purchase_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    crew_rate: str | None = Field(default=None, pattern=DECIMAL, max_length=20)
    crew_days: str | None = Field(default=None, pattern=DECIMAL, max_length=10)
    client_price: str | None = Field(default=None, pattern=DECIMAL, max_length=20)
    markup_pct: str | None = Field(default=None, pattern=DECIMAL, max_length=8)
    margin_pct: str | None = Field(default=None, pattern=DECIMAL, max_length=8)
    price_mode: Literal["margin"] | None = None
    product_id: str | None = Field(default=None, pattern=DIGITS, max_length=12)
    offer_id: str | None = Field(default=None, pattern=DIGITS, max_length=12)
    kind: Literal["goods", "service"] | None = None


class CalcTermsPatch(BaseModel):
    model_config = _STRICT

    payment_terms: str | None = Field(default=None, max_length=255)
    valid_until: dt.date | None = None
    delivery_days: int | None = Field(default=None, ge=0, le=3650)
    delivery_note: str | None = Field(default=None, max_length=255)
    #: Правка текста этого КП по языкам; пустой текст возвращает язык к шаблону вида «КП»
    cover_text: dict[Literal["ru", "uz", "en"], str] | None = None


class CalcLostIn(BaseModel):
    model_config = _STRICT

    reason: str = Field(min_length=1, max_length=1000)


class CalcWithdrawIn(BaseModel):
    model_config = _STRICT

    reason: str = Field(min_length=1, max_length=2000)
    #: id КП с карточки (обязательно): ERP откажет (409), если версия уже другая
    quote_id: int = Field(ge=1)


class CalcReviseIn(BaseModel):
    model_config = _STRICT

    #: id КП с карточки (обязательно): ERP откажет (409), если версия уже другая
    quote_id: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=2000)


class CalcParseIn(BaseModel):
    model_config = _STRICT

    text: str | None = Field(default=None, max_length=20000)


# --- перевод ответов ERP -----------------------------------------------------------------------


def calc_path(number: str) -> str:
    return f"/erp/calc/{segment(number)}"


def _id(value: Any) -> str | None:
    return None if value is None else str(value)


def _assignees(raw: list[dict[str, Any]]) -> list[CalcAssignee]:
    return [CalcAssignee(zone=a["zone"], name=a.get("name")) for a in raw]


def to_row(raw: dict[str, Any]) -> CalcRequestRow:
    deal = raw["deal"]
    number = deal_number(deal)
    request_number = deal.get("request_number")
    return CalcRequestRow(
        number=number,
        request_number=request_number if isinstance(request_number, str) else None,
        title=deal_title(deal),
        client=deal.get("client_name"),
        step=deal_step(deal),
        state=raw["state"],
        due=None if raw.get("waiting") is True else raw["due"],
        letter_number=raw["letter_number"],
        lines=raw["lines"],
        visas=CalcVisaIndicators(**raw["visas"]),
        responsible=deal.get("manager_name"),
        assignees=_assignees(raw["assignees"]),
        path=calc_path(number),
        crm_client_id=raw.get("crm_client_id"),
        crm_wait=raw.get("crm_wait"),
        **({"is_test": True} if deal.get("is_test") else {}),
    )


def _line(
    raw: dict[str, Any], *, cost: bool, zones: Collection[str], offers: bool, can_zone: bool
) -> CalcLine:
    """Строка: себестоимость (закупка, ставка и дни бригады) — `cost_margin` или держателю зоны
    строки; наценка — только `cost_margin`; цены поставщика — `supplier_prices` или держателю зоны
    товаров (решения архитектора по Q-D2-1-2 и Q-D2-1-4)."""
    zone_cost = cost or raw["zone"] in zones
    supplier = raw.get("supplier")
    supplier_model = None
    if isinstance(supplier, dict):
        supplier_model = CalcSupplier(
            name=supplier["name"],
            lead_days=supplier.get("lead_days"),
            min_order_qty=supplier["min_order_qty"],
            price_valid_until=supplier.get("price_valid_until"),
        )
        if offers and supplier.get("offer_price") is not None:
            supplier_model.offer_price = supplier.get("offer_price")
            supplier_model.offer_currency = supplier.get("offer_currency")
    visa = raw.get("visa")
    line = CalcLine(
        id=str(raw["id"]),
        name=raw["name"],
        article=raw.get("article") or "",
        product_id=_id(raw.get("product_id")),
        product_name=raw.get("product_name"),
        product_draft=bool(raw.get("product_draft")),
        catalog_hint=_catalog_hint(raw.get("catalog_hint")),
        match_mismatch=to_mismatches(raw.get("match_mismatch")),
        item=item_ref(raw.get("item")),
        kind=raw["kind"],
        zone=raw["zone"],
        group=raw["group"],
        quantity=raw["quantity"],
        unit=raw.get("unit") or "",
        unit_code=raw.get("unit_code") or None,
        stock=CalcStock(**raw["stock"]),
        supplier=supplier_model,
        lead_days=raw.get("lead_days"),
        crew_rate=raw.get("crew_rate") if zone_cost else None,
        crew_days=raw.get("crew_days") if zone_cost else None,
        client_price=raw["client_price"],
        visa=CalcLineVisa(**visa) if isinstance(visa, dict) else None,
        can_edit=bool(raw.get("can_edit")) and can_zone,
    )
    if "price_mode" in raw:
        line.price_mode = raw["price_mode"]
    if zone_cost:
        line.purchase_price = raw.get("purchase_price")
        line.purchase_currency = raw.get("purchase_currency")
        line.cost = raw.get("cost")
        line.allocated_cost = raw.get("allocated_cost")
        line.full_cost = raw.get("full_cost")
    if cost:
        line.markup_pct = raw.get("markup_pct")
        if "margin_target_pct" in raw:
            line.margin_target_pct = raw["margin_target_pct"]
        if "margin_pct" in raw:
            line.margin_pct = raw["margin_pct"]
        if "margin_below" in raw:
            line.margin_below = bool(raw["margin_below"])
    if offers:
        line.partner_price = _partner_price(raw.get("partner_price"))
    return line


ZONE_SECTIONS = {"goods": "erp.calc.goods", "services": "erp.calc.services"}


def zones_of(access: Mapping[str, str]) -> set[str]:
    """Зоны строк, которые сотрудник визирует (разделы каталога с уровнем «полный»)."""
    return {zone for zone, section in ZONE_SECTIONS.items() if access.get(section) == "full"}


def _terms(raw: Any) -> dict[str, CalcTerms]:
    """Условия КП, если ERP их прислал (старый ERP — без ключа `terms`)."""
    return {"terms": CalcTerms(**raw)} if isinstance(raw, dict) else {}


def _partner_option(raw: Any) -> CalcPartnerOption | None:
    if not isinstance(raw, dict):
        return None
    return CalcPartnerOption(**{**raw, "offer_id": str(raw["offer_id"])})


def _partner_price(raw: Any) -> CalcPartnerPrice | None:
    """Источник закупки и список цен партнёров (РАСЧ-1); старый ERP — без ключа."""
    if not isinstance(raw, dict):
        return None
    expired = raw.get("expired")
    return CalcPartnerPrice(
        source=_partner_option(raw.get("source")),
        options=[
            o for o in (_partner_option(x) for x in raw.get("options") or []) if o is not None
        ],
        expired=CalcPartnerExpired(**expired) if isinstance(expired, dict) else None,
        can_request=bool(raw.get("can_request")),
    )


def _catalog_hint(raw: Any) -> CalcCatalogHint | None:
    if not isinstance(raw, dict) or raw.get("id") is None or not raw.get("name"):
        return None
    return CalcCatalogHint(
        id=str(raw["id"]), name=str(raw["name"]), mismatch=to_mismatches(raw.get("mismatch"))
    )


def to_mismatches(raw: Any) -> list[CalcMismatch]:
    return [CalcMismatch(**row) for row in raw or [] if isinstance(row, dict)]


def _zone_states(raw: list[Any], mine: Collection[str]) -> list[CalcZoneState]:
    """«Взять расчёт» — только при разделе зоны Платформы, как и правка её строк."""
    states = [CalcZoneState.model_validate(z) for z in raw]
    for state in states:
        state.can_take = state.can_take and state.zone in mine
    return states


def to_sheet(raw: dict[str, Any], fields: Collection[str], access: Mapping[str, str]) -> CalcSheet:
    """Расчёт ERP -> ответ Платформы; поля с ограничением — только тем, кто их видит. Итоги
    себестоимости и наценки — только `cost_margin`; «только итоги» (`totals_only`, бухгалтер) — цены
    клиенту, итоги и НДС."""
    cost = "cost_margin" in fields
    zones = zones_of(access)
    offers = "supplier_prices" in fields or "goods" in zones
    deal = raw["deal"]
    number = deal_number(deal)
    task = raw["task"]
    task_model = CalcTask(
        letter_number=task["letter_number"],
        letter_subject=task.get("letter_subject") or "",
        resolution_text=task.get("resolution_text") or "",
        decided_at=task["decided_at"],
        decided_by=task.get("decided_by_name"),
        due=task["due"],
        assignees=_assignees(task.get("assignees") or []),
        zones=_zone_states(task.get("zones") or [], zones),
    )
    if cost:
        task_model.min_margin_pct = task.get("min_margin_pct")
    quote = raw.get("quote")
    totals = raw["totals"]
    totals_model = CalcTotals(client=totals["client"], vat_included=False)
    if cost and totals.get("purchase") is not None:
        totals_model.purchase = totals.get("purchase")
        totals_model.markup_pct = totals.get("markup_pct")
        if "margin_pct" in totals:
            totals_model.margin_pct = totals["margin_pct"]
            totals_model.threshold_pct = totals.get("threshold_pct")
        for key in ("deal_margin_pct", "target_pct", "rounding_step"):
            if key in totals:
                setattr(totals_model, key, totals[key])
        if "margin_below" in totals:
            totals_model.margin_below = bool(totals["margin_below"])
    request_number = deal.get("request_number")
    return CalcSheet(
        number=number,
        request_number=request_number if isinstance(request_number, str) else None,
        title=deal_title(deal),
        client=deal.get("client_name"),
        step=deal_step(deal),
        path=calc_path(number),
        task=task_model,
        request=CalcRequestText(
            text=raw["request"]["text"],
            lines=raw["request"]["lines"],
            files=parse_request_files(raw["request"].get("files")) or [],
            files_pending=raw["request"].get("files_pending") is True,
            crm_client_id=raw["request"].get("crm_client_id"),
        ),
        quote=None
        if not isinstance(quote, dict)
        else CalcQuote(
            number=quote.get("number"),
            version=quote["version"],
            state=quote["state"],
            quote_state=quote.get("quote_state"),
            director_comment=quote.get("director_comment"),
            rejected_by=quote.get("rejected_by"),
            reject_reason=quote.get("reject_reason"),
            can_revise=quote.get("can_revise") is True,
            who_can_revise=[
                CalcPerson.model_validate(p) for p in _list(quote.get("who_can_revise"))
            ],
            can_revise_before_send=quote.get("can_revise_before_send") is True,
            vat_rate=quote["vat_rate"],
            **_terms(quote.get("terms")),
        ),
        lines=[
            _line(
                item,
                cost=cost,
                zones=zones,
                offers=offers,
                can_zone=guard_passes(access, ZoneHolder),
            )
            for item in raw["lines"]
        ],
        totals=totals_model,
        visas=CalcVisaGroups(**raw["visas"]),
        ready=CalcReady(**raw["ready"]),
        rights=CalcRights(
            **{
                **raw["rights"],
                "cost": bool(raw["rights"]["cost"]) and cost,
                # Кнопка строк — по правилу отказа: право зоны (флаг ERP) и раздел зоны Платформы,
                # который BFF проверяет до ERP; суперпользователь ERP без раздела получил бы отказ
                "build": bool(raw["rights"]["build"]) and guard_passes(access, Builder),
                "goods": bool(raw["rights"]["goods"]) and "goods" in zones,
                "services": bool(raw["rights"]["services"]) and "services" in zones,
            }
        ),
        **({"close": CalcClose(**raw["close"])} if isinstance(raw.get("close"), dict) else {}),
        waiting=to_waiting(raw.get("waiting")),
    )


class CalcPrevious(BaseModel):
    """План 1.5: прошлый расчёт того же клиента — основа «Как в прошлой заявке»."""

    number: str
    title: str
    created_at: dt.datetime
    lines: int
    names: list[str]


class CalcPreviousPage(BaseModel):
    items: list[CalcPrevious]


class CalcCopyIn(BaseModel):
    model_config = _STRICT

    source: str = Field(min_length=1, max_length=40, description="Номер прошлой заявки (ЗВ-…)")


class CalcCopyResult(BaseModel):
    sheet: CalcSheet
    skipped: int = Field(ge=0)
