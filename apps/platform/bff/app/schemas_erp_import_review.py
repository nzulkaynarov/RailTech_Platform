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


class ImportReviewRow(Strict):
    id: uuid.UUID
    position: int
    origin: RowOrigin
    accepted: bool
    edited: list[str]
    values: dict[str, Cell]
    problems: list[str]
    match: ImportRowMatch | None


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
