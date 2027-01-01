"""Тела событий ERP, которые читает EDS: `erp.request.created`, `erp.quote.ready_for_approval` и документы проектов —
`erp.contract.status_changed`, `erp.invoice.*`, `erp.act.*` (D2-5; терпимое чтение, L10).

Лишние поля игнорируются; неверный тип или нет обязательного поля — ошибка обработчика (автоповтор, затем `failed`).
Схемы — `packages/contracts/events/erp/`.
"""

import datetime as dt
import uuid
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class _Tolerant(BaseModel):
    model_config = ConfigDict(extra="ignore")


class DealRef(_Tolerant):
    erp_deal_id: int
    number: str
    title: str = ""
    amount: str | None = None
    currency: str | None = None


class RequestPayload(_Tolerant):
    erp_request_id: int | None = None
    summary: str | None = None
    # Отправитель и менеджер письма (необязательные, с 2026-10-26, C1-G-7); старое событие их не несёт.
    company_name: str | None = None
    company_inn: str | None = None
    contact_name: str | None = None
    manager_crm_user_id: int | None = None
    # «Создать заявку» Платформы (W16-D1-2, необязательные): срочность и файл письма директору, загруженный менеджером.
    urgency: Literal["normal", "urgent"] | None = None
    letter_file_id: uuid.UUID | None = None
    request_number: str | None = None
    # РЕЗ-1: false — резолюция не нужна (настройка компании), ERP сам поставил расчёт; нет поля — нужна, как раньше.
    resolution_required: bool = True


class RequestCreated(_Tolerant):
    """`data` события `uz.railtech.erp.request.created.v1`."""

    erp_company_id: int | None = None
    crm_client_id: int | None = None
    deal: DealRef
    payload: RequestPayload = Field(default_factory=RequestPayload)


class VisaBy(_Tolerant):
    crm_user_id: int | None = None
    full_name: str


class Visa(_Tolerant):
    zone: Literal["goods", "services"]
    by: VisaBy
    at: AwareDatetime


class QuotePayload(_Tolerant):
    erp_quote_id: int
    number: str
    version: int
    client_name: str | None = None
    total: str
    currency: str
    cost: str | None = None
    margin_amount: str | None = None
    margin_pct: str
    margin_basis: Literal["deal"] | None = None
    min_margin_pct: str | None = None
    required_zones: list[Literal["goods", "services"]] = Field(default_factory=list)
    visas: list[Visa] = Field(default_factory=list)
    due: dt.date | None = None
    ready_at: AwareDatetime
    valid_until: dt.date | None = None
    eds_letter_id: uuid.UUID | None = None


class QuoteReady(_Tolerant):
    """`data` события `uz.railtech.erp.quote.ready_for_approval.v1`."""

    erp_company_id: int | None = None
    crm_client_id: int | None = None
    deal: DealRef
    payload: QuotePayload


class ProjectDocumentPayload(_Tolerant):
    """`payload` событий документов проекта: у договора — статус, у счёта — сумма, у акта — только номер."""

    number: str
    erp_contract_id: int | None = None
    erp_invoice_id: int | None = None
    erp_act_id: int | None = None
    status: Literal["project", "client_agreed", "issued_at_operator", "signed", "rejected", "cancelled"] | None = None
    amount: str | None = None
    currency: str | None = None


class ProjectDocumentEvent(_Tolerant):
    """`data` событий `contract.status_changed`, `invoice.*` и `act.*` (перечень — `EVENT_STATUS`)."""

    erp_company_id: int | None = None
    crm_client_id: int | None = None
    deal: DealRef
    payload: ProjectDocumentPayload


class SigningObject(_Tolerant):
    kind: Literal["quote", "contract", "invoice", "act"]
    object_id: int
    number: str
    version: int | None = None
    amount_tiyins: int
    currency: str
    title: str
    deal_id: int | None = None
    erp_company_id: int | None = None


class SigningPerson(_Tolerant):
    crm_user_id: int
    name: str
    position: str = ""


class RecordedSigner(_Tolerant):
    """The event schema asks for the account only."""

    crm_user_id: int
    name: str = ""
    position: str = ""


class SigningRequestedEvent(_Tolerant):
    """`data` события `uz.railtech.erp.signing.requested.v1` (SIGN-4, ADR-0024)."""

    object: SigningObject
    requested_by: SigningPerson
    requested_signer: SigningPerson | None = None
    #: SIGN-DEPUTY-3: who ERP already recorded as our signer of this document
    recorded_signer: RecordedSigner | None = None
    actor: dict[str, Any] = Field(default_factory=dict)


class WithdrawnObject(_Tolerant):
    kind: Literal["quote", "contract", "invoice", "act"]
    object_id: int
    number: str
    version: int


class SigningWithdrawnEvent(_Tolerant):
    """`data` of `uz.railtech.erp.signing.withdrawn.v1`: ERP took back the request for this edition."""

    object: WithdrawnObject
    requested_at: dt.datetime
    withdrawn_at: dt.datetime
    reason: str


class DealLost(_Tolerant):
    """`data` события `uz.railtech.erp.deal.lost.v1`: EDS читает только сделку (ЛХ-2: круг КП снимается)."""

    deal: DealRef


class ImportParsed(_Tolerant):
    """`data` события `erp.import.parsed` (ИМП-1б, ADR-0034 §4 п. 2): итог чтения файла импорта в ERP."""

    import_id: uuid.UUID
    part_id: uuid.UUID | None = None
    author_ref: int | None = None
    state: Literal["awaiting_review", "unreadable"]
    proposed_type_code: str | None = None
    rows_count: int = 0
    proposals_count: int = 0
    reason: str | None = None


class ImportAppliedRecord(_Tolerant):
    kind: str
    id: str
    label: str | None = None
    parent_ref: str | None = None
    action: Literal["created", "updated"] = "created"


class ImportAppliedTotal(_Tolerant):
    kind: str
    created: int = 0
    updated: int = 0


class ImportApplied(_Tolerant):
    """`data` события `erp.import.applied` (ИМП-1б-2, ADR-0034 §4 п. 3): что ERP создала и обновила по импорту."""

    import_id: uuid.UUID
    part_id: uuid.UUID | None = None
    author_ref: int | None = None
    type_code: str | None = None
    records: list[ImportAppliedRecord] = []
    totals: list[ImportAppliedTotal] = []


class ImportRemovedRecord(_Tolerant):
    kind: str
    id: str


class ImportCancelled(_Tolerant):
    """`data` события `erp.import.cancelled` (ADR-0034 §2): ERP отменила импорт и удалила созданное им."""

    import_id: uuid.UUID
    part_id: uuid.UUID | None = None
    author_ref: int | None = None
    cancelled_by: int | None = None
    cancelled_at: AwareDatetime
    removed_records: list[ImportRemovedRecord] = []
