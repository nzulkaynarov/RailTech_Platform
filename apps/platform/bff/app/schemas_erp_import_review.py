"""Окно проверки импорта (контракт BFF: `/erp/imports/{id}/…`, ИМП-2А, ADR-0034 §3, §6).

Черновик разбора, отметки строк, сопоставление с каталогом, применение и отмена — в ERP;
BFF ничего не решает и не пересчитывает: проверяет форму ответа ERP, права раздела и отдаёт
как есть. Номер для показа берёт экран из реестра EDS.
"""

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Cell = str | int | float
TypeCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
ReviewState = Literal["parsing", "awaiting_review", "unreadable", "applied", "cancelled"]
RowOrigin = Literal["document", "proposed", "manual"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImportCardRef(Strict):
    id: int
    name: str
    brand: str
    mpn: str


class ImportRowMatch(Strict):
    status: Literal["exists", "new"]
    product: ImportCardRef | None
    similar: list[ImportCardRef]


class ImportRowUnit(Strict):
    code: str
    label: str


class ImportReviewRow(Strict):
    id: uuid.UUID
    position: int
    origin: RowOrigin
    accepted: bool
    edited: list[str]
    values: dict[str, Cell]
    problems: list[str]
    match: ImportRowMatch | None
    unit: ImportRowUnit | None = Field(
        default=None,
        description="Единица строки заявки по справочнику; null — единицы нет или её не узнали",
    )


class ImportReviewTypeInfo(Strict):
    code: TypeCode | None
    proposed: TypeCode | None
    confirmed: TypeCode | None
    options: list[TypeCode]


class ImportReviewHeader(Strict):
    supplier_company_id: int | None = None
    supplier_name: str | None = None
    valid_from: dt.date | None = None
    valid_until: dt.date | None = None
    company_id: int | None = Field(default=None, description="Заявка: выбранная компания")
    company_name: str | None = Field(default=None, description="Заявка: название компании")
    contact_id: int | None = Field(default=None, description="Заявка: выбранный человек")
    needed_by: dt.date | None = Field(default=None, description="Заявка: принятый срок «Нужно к»")


class RequestCompany(Strict):
    id: int
    name: str
    inn: str
    source: Literal["chosen"] = Field(
        description="Компанию выбирает человек, сама она не подставляется"
    )


class RequestCandidate(Strict):
    company_id: int
    name: str
    inn: str
    reason: str = Field(
        description="Почему кандидат: tax_id, email, name… — пусто, если сопоставитель не назвал"
    )


class RequestContact(Strict):
    id: int | None = Field(description="null — человека ещё нет, он заведётся из подписи письма")
    name: str
    position: str
    phone: str
    email: str
    source: Literal["chosen", "letter_match", "from_letter", "primary"] | None = None


class RequestLetterPerson(Strict):
    name: str
    position: str
    phone: str
    email: str


class RequestTarget(Strict):
    company: RequestCompany | None
    contact: RequestContact | None
    contact_hint: RequestContact | None = Field(
        description="Человек компании с тем же именем: подсказка, к заявке сам не привязывается"
    )
    contacts: list[RequestContact] = Field(description="Люди выбранной компании")
    candidates: list[RequestCandidate] = Field(
        description="Кандидаты сопоставителя, надёжное совпадение первым; выбор — действие человека"
    )
    units: list[ImportRowUnit] = Field(description="Единицы справочника для выбора в строке")
    from_letter: RequestLetterPerson | None
    summary: str = Field(description="Суть заявки: из письма, иначе наименования строк")
    needed_by: dt.date | None = Field(
        description="Принятый срок «Нужно к»; в заявку идёт только он"
    )
    needed_by_proposed: dt.date | None = Field(
        description="Срок, который предложил разбор и человек пока не принял"
    )
    request_date: dt.date | None = Field(description="Дата документа; заявка датируется ею")
    historical: bool = Field(description="Документ прошлых дат: расчёт и стадия не запускаются")


class ImportReviewCounts(Strict):
    rows: int
    proposed: int
    problems: int
    exists: int
    similar: int


class ImportReview(Strict):
    import_id: uuid.UUID
    number: str
    state: ReviewState
    reason: str | None
    file_name: str
    type: ImportReviewTypeInfo
    header: ImportReviewHeader
    recognized_header: dict[str, Any] = Field(
        description="Шапка письма или заявки, как её прочитал разбор: кандидаты контрагента с "
        "причиной, лицо, номера, даты; у прайса пусто"
    )
    rows: list[ImportReviewRow]
    counts: ImportReviewCounts
    editable: bool
    can_apply: bool
    applied_at: dt.datetime | None
    request: RequestTarget | None = Field(
        default=None, description="Только у заявки: для кого и что будет создано"
    )
    result: dict[str, Any] | None


class ImportCompareField(Strict):
    field: str
    row: str
    card: str
    differs: bool


class ImportCompare(Strict):
    product: ImportCardRef
    fields: list[ImportCompareField]


class ImportAccepted(Strict):
    accepted: int


class ImportApplied(Strict):
    state: Literal["applied"]
    result: dict[str, Any]


class ImportCheckRow(Strict):
    """Причины по строке окна из тестового прогона: ошибки пропускают строку при применении,
    замечания — нет."""

    row_id: uuid.UUID
    errors: list[str]
    warnings: list[str]


class ImportChecked(Strict):
    """«Проверить» до применения: отчёт движка (как у итога применения, ничего не записано) и
    причины по строкам."""

    report: dict[str, Any]
    rows: list[ImportCheckRow]


class ImportRowValues(Strict):
    values: dict[str, Cell | None] = Field(max_length=40)


class ImportAcceptBody(Strict):
    row_ids: list[uuid.UUID] | None = Field(default=None, max_length=5000)


class ImportTypeBody(Strict):
    type_code: TypeCode


class ImportHeaderBody(Strict):
    supplier_company_id: int | None = None
    valid_from: dt.date | None = None
    valid_until: dt.date | None = None
    company_id: int | None = None
    contact_id: int | None = None
    needed_by: dt.date | None = None


class ProvenanceEntry(Strict):
    value: Any
    previous_value: Any
    how: str
    origin: dict[str, Any]
    author: dict[str, Any]
    approved_by: str | None
    approved_at: dt.datetime | None
    at: dt.datetime


class ProvenanceField(Strict):
    field: str
    current: ProvenanceEntry
    history: list[ProvenanceEntry]


class ProvenanceTrail(Strict):
    record: dict[str, Any]
    beginning: dict[str, Any]
    fields: list[ProvenanceField]


class ProvenancePrice(ProvenanceTrail):
    supplier_id: int


class CardProvenance(ProvenanceTrail):
    prices: list[ProvenancePrice] | None
