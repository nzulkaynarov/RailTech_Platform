"""Органайзер · Люди: контакты клиентов и партнёров (FR-11, пункт 0.11 плана 2026-11-12).

BFF читает ERP `parties/people/` с токеном сотрудника: контакты клиентов своей компании (туда же
ERP проецирует контакты клиентов CRM) и партнёров. Раздел `chats.internal` — чтение; ERP сам
ограничивает книгой своей компании. Телефон и почта в список не входят (NAVIGATION «Люди»): их
открывает `reveal` — сначала запись `contact.reveal` в журнал CRM, потом ERP по одному человеку;
журнал не принял запись — контактов нет.
"""

from datetime import date
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, Path, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.clients.erp_company import ErpCompany, erp_error
from app.deps import Authed, require, require_any
from app.errors import PlatformError, backend_reason, backend_unavailable, from_backend
from app.schemas_bank_changes import (
    BankChangeItem,
    PartnerBankAccountOnBehalfRequest,
    to_item,
)
from app.schemas_crm_leads import PartnerHint
from app.schemas_do_not_work import DoNotWork
from app.schemas_erp_catalog import page_meta, rows_of
from app.schemas_pictures import company_logo_url, contact_photo_url
from app.schemas_supplier_access import (
    CabinetTruth,
    CounterpartyRoleState,
    cabinet_truth_of,
    role_states_of,
)

router = APIRouter(tags=["chats"])

Reader = Annotated[Authed, Depends(require("chats.internal", "read"))]
Kind = Literal["client", "partner"]


class CounterpartyRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str


class CounterpartyPerson(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    position: str | None
    has_email: bool
    has_phone: bool
    is_primary: bool
    company: CounterpartyRef
    kind: Kind
    # КОНТР-1б: роли компании человека: «Кто это» идёт по ним, держит обе — он на обеих вкладках
    roles: list[Kind]
    # СУЩ-3: фото контакта только через BFF, `?v=` — версия; `None` — инициалы
    photo_url: str | None = None
    # ЕД-3: логотип компании человека (пакетно, как в реестрах); `None` — буквы названия
    company_logo_url: str | None = None


class CounterpartyContacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    phone: str | None
    email: str | None


class CounterpartyPersonPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[CounterpartyPerson]
    total: int
    page: int
    page_size: int


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def to_person(row: dict[str, Any]) -> CounterpartyPerson:
    raw = row.get("company")
    company: dict[str, Any] = raw if isinstance(raw, dict) else {}
    return CounterpartyPerson(
        id=str(row["id"]),
        name=str(row.get("name") or ""),
        position=_text(row.get("position")),
        has_email=bool(row.get("has_email")),
        has_phone=bool(row.get("has_phone")),
        is_primary=bool(row.get("is_primary")),
        company=CounterpartyRef(id=str(company.get("id", "")), name=str(company.get("name") or "")),
        kind="client" if row.get("kind") == "client" else "partner",
        roles=[r for r in (row.get("roles") or []) if r in ("client", "partner")],
        photo_url=contact_photo_url(row.get("id"), row.get("photo_version")),
    )


@router.get(
    "/people/contacts",
    response_model=CounterpartyPersonPage,
    operation_id="listCounterpartyPeople",
)
async def list_people(
    authed: Reader,
    kind: Kind | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 100,
) -> CounterpartyPersonPage:
    wanted = {"kind": kind, "q": q, "page": page, "page_size": page_size}
    params = {k: v for k, v in wanted.items() if v not in (None, "")}
    data = await ErpCompany(authed.call).data("GET", "parties/people/", params=params)
    items = [to_person(row) for row in rows_of(data) if "id" in row]
    # Импорт здесь: `row_logos` тянет `people_pictures`, а тот — этот модуль
    from app.row_logos import company_logos

    logos = await company_logos(
        authed, [int(p.company.id) for p in items if p.company.id.isdigit()]
    )
    for person in items:
        if person.company.id.isdigit():
            person.company_logo_url = logos.get(int(person.company.id))
    return CounterpartyPersonPage(items=items, **page_meta(data, page, page_size))


ContactId = Annotated[str, Path(pattern=r"^[0-9]+$")]


@router.post(
    "/people/contacts/{id}/reveal",
    response_model=CounterpartyContacts,
    operation_id="revealCounterpartyContacts",
)
async def reveal_contacts(id: ContactId, authed: Reader) -> CounterpartyContacts:
    erp = ErpCompany(authed.call)
    raw = await erp.data("GET", f"parties/people/{id}/")
    row: dict[str, Any] = raw if isinstance(raw, dict) else {}
    name = str(row.get("name") or id)
    # Сначала журнал: показ без записи «кто, когда, чьи» не допускается.
    try:
        response = await authed.call(
            "crm",
            "POST",
            "/api/v1/audit/contact-reveal",
            json={"contact": id, "name": name},
            preparatory=True,
        )
        recorded = response.status_code == status.HTTP_204_NO_CONTENT
    except PlatformError:
        recorded = False
    if not recorded:
        raise PlatformError(
            "BACKEND_UNAVAILABLE",
            "Журнал недоступен — контакты не показаны, повторите чуть позже.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return CounterpartyContacts(
        id=str(row.get("id", id)), phone=_text(row.get("phone")), email=_text(row.get("email"))
    )


StaffId = Annotated[str, Path(pattern=r"^[1-9][0-9]*$")]


@router.post(
    "/people/staff/{id}/reveal",
    response_model=CounterpartyContacts,
    operation_id="revealStaffContacts",
)
async def reveal_staff_contacts(id: StaffId, authed: Reader) -> CounterpartyContacts:
    """Телефон и почта коллеги из профиля CRM. Запись журнала `contact.reveal` и ответ — одна
    транзакция CRM: нет записи — нет и контактов (решение 10.11)."""
    response = await authed.call("crm", "POST", f"/api/v1/staff/{id}/contacts", preparatory=True)
    if response.status_code != status.HTTP_200_OK:
        raise from_backend("crm", response)
    body = response.json()
    row: dict[str, Any] = body if isinstance(body, dict) else {}
    return CounterpartyContacts(id=id, phone=_text(row.get("phone")), email=_text(row.get("email")))


# --- Карточка контрагента: одна компания во всех ролях (ADR-0028, СУЩ-2.5) -----------------------

# Карточку открывают из «Контактов»: клиентов видит `crm.clients`, партнёров каталога — `erp.stock`
CardReader = Annotated[Authed, Depends(require_any(("crm.clients", "read"), ("erp.stock", "read")))]
# Роли «поставщик» и «изготовитель» отмечает тот, кто ведёт поставщиков (ERP `supply.manage`)
CardWriter = Annotated[Authed, Depends(require("erp.stock", "full"))]
CompanyId = Annotated[str, Path(pattern=r"^[0-9]+$")]
RoleCode = Literal["supplier", "manufacturer", "client"]


class CounterpartyRoles(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client: bool
    supplier: bool
    manufacturer: bool
    partner: bool
    organization: bool


class CounterpartyCardPerson(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    position: str | None
    is_primary: bool
    has_cabinet: bool
    # КЛИЕНТ-1: «Может подтверждать» — без права контакт в Кабинете только смотрит
    can_act: bool
    has_phone: bool
    has_email: bool
    photo_url: str | None = None


class CounterpartyAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    currency: str | None
    bank_name: str
    bank_country: str | None
    account: str
    mfo: str
    swift: str
    is_default: bool


class CounterpartyContractTerm(BaseModel):
    """Срок договора с контрагентом (ДС-1): действующий или последний подписанный договор."""

    model_config = ConfigDict(extra="forbid")
    contract_id: int
    number: str
    state: Literal["open", "renews", "ends", "expired"]
    valid_until: date | None
    last_notice_date: date | None
    foreign: bool
    blocks_new_work: bool


class CounterpartyCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    inn: str | None
    registration_number: str | None
    country: str | None
    legal_address: str | None
    crm_client_id: int | None
    roles: CounterpartyRoles
    # КОНТР-1б: роли списком с состоянием каждой; карточка, список и «Люди» читают их
    role_states: list[CounterpartyRoleState]
    cabinet: CabinetTruth
    people: list[CounterpartyCardPerson]
    bank_accounts: list[CounterpartyAccount]
    accounts_masked: bool
    brands: list[CounterpartyRef]
    do_not_work: DoNotWork | None = None
    # ТЕСТ-1: тестовая компания — метка «Тестовая» и действие «Снять отметку»
    is_test: bool = False
    contract_term: CounterpartyContractTerm | None = None
    # ЕД-5: логотип только через BFF, `?v=` — версия; `None` — буквы названия
    logo_url: str | None = None


class CounterpartyRoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: RoleCode
    on: bool


def _rows(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def to_contract_term(raw: Any) -> CounterpartyContractTerm | None:
    if not isinstance(raw, dict):
        return None
    try:
        return CounterpartyContractTerm(
            contract_id=raw["contract_id"],
            number=str(raw.get("number") or ""),
            state=raw.get("state"),
            valid_until=raw.get("valid_until"),
            last_notice_date=raw.get("last_notice_date"),
            foreign=bool(raw.get("foreign")),
            blocks_new_work=bool(raw.get("blocks_new_work")),
        )
    except (KeyError, ValueError):
        return None


def to_do_not_work(raw: Any) -> DoNotWork | None:
    return DoNotWork.model_validate(raw) if isinstance(raw, dict) else None


def to_card(raw: Any) -> CounterpartyCard:
    row: dict[str, Any] = raw if isinstance(raw, dict) else {}
    roles: dict[str, Any] = row["roles"] if isinstance(row.get("roles"), dict) else {}
    client = row.get("crm_client_id")
    return CounterpartyCard(
        id=str(row.get("id", "")),
        name=str(row.get("name") or ""),
        inn=_text(row.get("inn")),
        registration_number=_text(row.get("registration_number")),
        country=_text(row.get("country")),
        legal_address=_text(row.get("legal_address")),
        crm_client_id=client if isinstance(client, int) else None,
        logo_url=company_logo_url(row.get("id"), row.get("logo_version")),
        roles=CounterpartyRoles(
            client=bool(roles.get("client")),
            supplier=bool(roles.get("supplier")),
            manufacturer=bool(roles.get("manufacturer")),
            partner=bool(roles.get("partner")),
            organization=bool(roles.get("organization")),
        ),
        role_states=role_states_of(row.get("role_states")),
        cabinet=cabinet_truth_of(row.get("cabinet")),
        people=[
            CounterpartyCardPerson(
                id=str(person.get("id", "")),
                name=str(person.get("name") or ""),
                position=_text(person.get("position")),
                is_primary=bool(person.get("is_primary")),
                has_cabinet=bool(person.get("has_cabinet")),
                can_act=bool(person.get("can_act")),
                has_phone=bool(person.get("has_phone")),
                has_email=bool(person.get("has_email")),
                photo_url=contact_photo_url(person.get("id"), person.get("photo_version")),
            )
            for person in _rows(row.get("people"))
        ],
        bank_accounts=[
            CounterpartyAccount(
                id=str(account.get("id", "")),
                currency=_text(account.get("currency")),
                bank_name=str(account.get("bank_name") or ""),
                bank_country=_text(account.get("bank_country")),
                account=str(account.get("account") or ""),
                mfo=str(account.get("mfo") or ""),
                swift=str(account.get("swift") or ""),
                is_default=bool(account.get("is_default")),
            )
            for account in _rows(row.get("bank_accounts"))
        ],
        accounts_masked=bool(row.get("accounts_masked")),
        brands=[
            CounterpartyRef(id=str(brand.get("id", "")), name=str(brand.get("name") or ""))
            for brand in _rows(row.get("brands"))
        ],
        do_not_work=to_do_not_work(row.get("do_not_work")),
        is_test=bool(row.get("is_test")),
        contract_term=to_contract_term(row.get("contract_term")),
    )


@router.get(
    "/people/counterparties/{id}",
    response_model=CounterpartyCard,
    operation_id="getCounterparty",
)
async def get_counterparty(id: CompanyId, authed: CardReader) -> CounterpartyCard:
    return to_card(await ErpCompany(authed.call).data("GET", f"parties/organizations/{id}/"))


@router.get(
    "/people/clients/{id}/counterparty",
    response_model=CounterpartyCard,
    operation_id="getCounterpartyByClient",
)
async def get_counterparty_by_client(id: CompanyId, authed: CardReader) -> CounterpartyCard:
    """Компания ERP клиента CRM; клиент ещё не передан в ERP — 404."""
    data = await ErpCompany(authed.call).data("GET", f"parties/crm-clients/{id}/organization/")
    return to_card(data)


@router.post(
    "/people/counterparties/{id}/roles",
    response_model=CounterpartyCard,
    operation_id="setCounterpartyRole",
)
async def set_counterparty_role(
    id: CompanyId, body: CounterpartyRoleIn, authed: CardWriter
) -> CounterpartyCard:
    data = await ErpCompany(authed.call).data(
        "POST", f"parties/organizations/{id}/roles/", json={"role": body.role, "on": body.on}
    )
    return to_card(data)


NotClientWriter = Annotated[
    Authed, Depends(require_any(("crm.clients", "full"), ("erp.stock", "full")))
]


class NotClientHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quotes_sent: int
    contracts: int
    invoices: int
    projects: int


class NotClientPlan(BaseModel):
    """«Не клиент» (КОНТР-1б): что изменится или изменилось; числа и номера заявок, без ПД."""

    model_config = ConfigDict(extra="forbid")
    company_id: str
    dry_run: bool
    is_client: bool
    has_client_record: bool
    requests_to_close: list[str]
    requests_kept: list[str]
    history: NotClientHistory
    has_history: bool
    contacts: int
    contacts_with_cabinet: int
    remaining_roles: list[CounterpartyRoleState]
    requests_closed: list[str] = Field(default_factory=list)
    candidate_entry: bool = False


class NotClientResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    result: NotClientPlan
    card: CounterpartyCard


def to_not_client_plan(raw: Any) -> NotClientPlan:
    row: dict[str, Any] = raw if isinstance(raw, dict) else {}
    history: dict[str, Any] = row["history"] if isinstance(row.get("history"), dict) else {}

    def numbers(key: str) -> list[str]:
        value = row.get(key)
        return [str(v) for v in value] if isinstance(value, list) else []

    return NotClientPlan(
        company_id=str(row.get("company_id", "")),
        dry_run=bool(row.get("dry_run")),
        is_client=bool(row.get("is_client")),
        has_client_record=bool(row.get("has_client_record")),
        requests_to_close=numbers("requests_to_close"),
        requests_kept=numbers("requests_kept"),
        history=NotClientHistory(
            quotes_sent=int(history.get("quotes_sent") or 0),
            contracts=int(history.get("contracts") or 0),
            invoices=int(history.get("invoices") or 0),
            projects=int(history.get("projects") or 0),
        ),
        has_history=bool(row.get("has_history")),
        contacts=int(row.get("contacts") or 0),
        contacts_with_cabinet=int(row.get("contacts_with_cabinet") or 0),
        remaining_roles=role_states_of(row.get("remaining_roles")),
        requests_closed=numbers("requests_closed"),
        candidate_entry=bool(row.get("candidate_entry")),
    )


@router.get(
    "/people/counterparties/{id}/not-client",
    response_model=NotClientPlan,
    operation_id="getCounterpartyNotClientPlan",
)
async def get_not_client_plan(id: CompanyId, authed: CardReader) -> NotClientPlan:
    """«Не клиент»: что сделает действие и что в компании настоящее (КП, договоры, счета)."""
    data = await ErpCompany(authed.call).data("GET", f"parties/organizations/{id}/not-client/")
    return to_not_client_plan(data)


@router.post(
    "/people/counterparties/{id}/not-client",
    response_model=NotClientResult,
    operation_id="setCounterpartyNotClient",
)
async def set_counterparty_not_client(id: CompanyId, authed: NotClientWriter) -> NotClientResult:
    """Снять роль клиента, поставленную по ошибке: заявки закрываются «заведена по ошибке»,
    компания выходит из «Клиентов»; история не блокирует. Право — как на реквизиты."""
    data = await ErpCompany(authed.call).data("POST", f"parties/organizations/{id}/not-client/")
    row: dict[str, Any] = data if isinstance(data, dict) else {}
    return NotClientResult(
        result=to_not_client_plan(row.get("result")), card=to_card(row.get("card"))
    )


class CounterpartyRequisitesIn(BaseModel):
    """Реквизиты контрагента (СУЩ-2.7): только переданные поля; их ведёт ERP, CRM — снимок."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=255)
    inn: str | None = Field(default=None, pattern=r"^\d{9}$")
    registration_number: str | None = Field(default=None, max_length=64)
    legal_address: str | None = Field(default=None, max_length=1000)


RequisitesWriter = Annotated[
    Authed, Depends(require_any(("crm.clients", "full"), ("erp.stock", "full")))
]


@router.patch(
    "/people/counterparties/{id}",
    response_model=CounterpartyCard,
    operation_id="updateCounterpartyRequisites",
)
async def update_counterparty_requisites(
    id: CompanyId, body: CounterpartyRequisitesIn, authed: RequisitesWriter
) -> CounterpartyCard:
    sent = body.model_dump(exclude_unset=True)
    if "inn" in sent:
        sent["tin"] = sent.pop("inn")
    data = await ErpCompany(authed.call).data("PATCH", f"parties/organizations/{id}/", json=sent)
    return to_card(data)


@router.post(
    "/people/counterparties/{id}/bank-account-on-behalf",
    response_model=BankChangeItem,
    status_code=status.HTTP_201_CREATED,
    operation_id="recordPartnerBankAccount",
)
async def record_partner_bank_account(
    id: CompanyId, body: PartnerBankAccountOnBehalfRequest, authed: RequisitesWriter
) -> BankChangeItem:
    """Новый счёт партнёра или клиента без Кабинета со слов (ПАРТНЁР-ЗАМЕЧАНИЯ, КЛИЕНТ-ЗАМЕЧАНИЯ).

    Счёт не действует, пока его не подтвердят в очереди «Смена реквизитов»; право
    (`supply.manage` для партнёра, `deal.manage` для клиента) и один запрос на компанию
    проверяет ERP.
    """
    raw = await ErpCompany(authed.call).data(
        "POST", f"parties/organizations/{id}/bank-account-on-behalf/", json=body.for_erp()
    )
    return to_item(raw)


class DoNotWorkIn(BaseModel):
    """«Не работать» (Х-8): причина — обязательный текст, дата окончания — по желанию."""

    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=1000)
    until: date | None = None


@router.post(
    "/people/counterparties/{id}/do-not-work",
    response_model=CounterpartyCard,
    operation_id="setCounterpartyDoNotWork",
)
async def set_counterparty_do_not_work(
    id: CompanyId, body: DoNotWorkIn, authed: RequisitesWriter
) -> CounterpartyCard:
    """Отметить «Не работать» (Х-8); право — как на реквизиты (ERP deal.manage, supply.manage)."""
    sent = {"reason": body.reason, "until": body.until.isoformat() if body.until else None}
    data = await ErpCompany(authed.call).data(
        "POST", f"parties/organizations/{id}/do-not-work/", json=sent
    )
    return to_card(data)


@router.delete(
    "/people/counterparties/{id}/do-not-work",
    response_model=CounterpartyCard,
    operation_id="clearCounterpartyDoNotWork",
)
async def clear_counterparty_do_not_work(
    id: CompanyId, authed: RequisitesWriter
) -> CounterpartyCard:
    """Снять «Не работать» (Х-8); повтор безопасен."""
    data = await ErpCompany(authed.call).data("DELETE", f"parties/organizations/{id}/do-not-work/")
    return to_card(data)


@router.post(
    "/people/counterparties/{id}/test",
    response_model=CounterpartyCard,
    operation_id="setCounterpartyTest",
)
async def set_counterparty_test(id: CompanyId, authed: RequisitesWriter) -> CounterpartyCard:
    """Отметить «Тестовая» (ТЕСТ-1): компания уходит из рабочих списков и счётчиков, видна на
    вкладке «Тестовые»; ничего не удаляется. Право — как на реквизиты; повтор безопасен."""
    data = await ErpCompany(authed.call).data("POST", f"parties/organizations/{id}/test/")
    return to_card(data)


@router.delete(
    "/people/counterparties/{id}/test",
    response_model=CounterpartyCard,
    operation_id="clearCounterpartyTest",
)
async def clear_counterparty_test(id: CompanyId, authed: RequisitesWriter) -> CounterpartyCard:
    """Снять отметку «Тестовая» (ТЕСТ-1); компания возвращается в рабочие списки."""
    data = await ErpCompany(authed.call).data("DELETE", f"parties/organizations/{id}/test/")
    return to_card(data)


# --- «Ш»: адресат письма из контрагентов ---------------------------------------------------------

Writer = Annotated[Authed, Depends(require("eds.memo.create", "full"))]


class EdsAddressee(BaseModel):
    """Организация-контрагент для поля «Организация» письма: реквизиты, не личные контакты."""

    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    inn: str | None
    email: str | None
    attention: str | None
    kind: Kind


class EdsAddresseeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=255)
    inn: str | None = Field(default=None, pattern=r"^\d{9}$")
    legal_address: str | None = Field(default=None, max_length=500)


class EdsAddresseeList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[EdsAddressee]


def to_addressee(row: dict[str, Any]) -> EdsAddressee:
    return EdsAddressee(
        id=str(row["id"]),
        name=str(row.get("name") or ""),
        inn=_text(row.get("inn")),
        email=_text(row.get("email")),
        attention=_text(row.get("contact_person")),
        kind="client" if row.get("kind") == "client" else "partner",
    )


@router.get(
    "/eds/addressees",
    response_model=EdsAddresseeList,
    operation_id="searchEdsAddressees",
    tags=["eds-documents"],
)
async def search_addressees(
    authed: Writer,
    q: Annotated[str, Query(min_length=2, max_length=100)],
) -> EdsAddresseeList:
    """Клиенты и партнёры из ERP по названию или ИНН — первые 10; ручной ввод адресата остаётся."""
    data = await ErpCompany(authed.call).data(
        "GET", "parties/organizations/", params={"q": q, "page_size": 10}
    )
    return EdsAddresseeList(
        items=[to_addressee(row) for row in rows_of(data) if "id" in row and row.get("name")]
    )


@router.post(
    "/eds/addressees",
    response_model=EdsAddressee,
    status_code=status.HTTP_201_CREATED,
    operation_id="createEdsAddressee",
    tags=["eds-documents"],
)
async def create_addressee(authed: Writer, body: EdsAddresseeIn) -> EdsAddressee:
    """Адресата нет в контрагентах — организация заводится из письма (ADR-0028 п. 5)."""
    card = await ErpCompany(authed.call).data(
        "POST",
        "parties/organizations/",
        json={
            "name": body.name,
            "tin": body.inn,
            "legal_address": body.legal_address or "",
        },
    )
    return to_addressee({**card, "kind": "client" if card["roles"]["client"] else "partner"})


class EdsAddresseePerson(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    position: str | None


class EdsAddresseePeople(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[EdsAddresseePerson]


@router.get(
    "/eds/addressees/{id}/people",
    response_model=EdsAddresseePeople,
    operation_id="listEdsAddresseePeople",
    tags=["eds-documents"],
)
async def addressee_people(id: CompanyId, authed: Writer) -> EdsAddresseePeople:
    """«Кому — человек» письма (СУЩ-2.6): люди компании из карточки ERP, без телефонов и почты."""
    card = await ErpCompany(authed.call).data("GET", f"parties/organizations/{id}/")
    return EdsAddresseePeople(
        items=[
            EdsAddresseePerson(
                id=str(person["id"]),
                name=str(person.get("name") or ""),
                position=_text(person.get("position")),
            )
            for person in card.get("people") or []
            if "id" in person
        ]
    )


# --- Контрагенты для выбора: одно поле компании и человека во всех формах (ЕД-6) ------------------

# Поле выбора стоит в формах разных разделов: заявка (`erp.calc`), заказ поставщику и бренд
# (`erp.stock`),
# клиенты (`crm.clients`), письмо (`eds.memo.create`). Достаточно любого; решающее слово за ERP.
PickerReader = Annotated[
    Authed,
    Depends(
        require_any(
            ("crm.clients", "read"),
            ("erp.stock", "read"),
            ("erp.calc", "read"),
            ("eds.memo.create", "read"),
        )
    ),
]
PickerWriter = Annotated[
    Authed,
    Depends(
        require_any(
            ("crm.clients", "full"),
            ("erp.stock", "full"),
            ("erp.calc", "full"),
            ("eds.memo.create", "full"),
        )
    ),
]
PickerRole = Literal["client", "supplier", "manufacturer", "partner", "organization"]
NewRole = Literal["organization", "supplier", "manufacturer"]


class CounterpartyPick(BaseModel):
    """Строка поля выбора контрагента: название, ИНН, страна и роли для подсказки."""

    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    inn: str | None
    country: str | None
    roles: CounterpartyRoles
    crm_client_id: int | None
    email: str | None
    logo_url: str | None = None
    # PARTNER-GUARD: компания уже на пути партнёра (заявка, приглашён, поставщик) — решает ERP
    partner_hint: PartnerHint | None = None


class CounterpartyPickList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[CounterpartyPick]


class CounterpartyPickIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=255)
    inn: str | None = Field(default=None, pattern=r"^\d{9}$")
    country_id: int | None = Field(default=None, ge=1)
    address: str | None = Field(default=None, max_length=500)
    role: NewRole = "organization"


class CounterpartyPersonPick(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    position: str | None
    email: str | None
    is_primary: bool
    photo_url: str | None = None


class CounterpartyPersonPickList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[CounterpartyPersonPick]


def _roles(raw: Any) -> CounterpartyRoles:
    roles: dict[str, Any] = raw if isinstance(raw, dict) else {}
    return CounterpartyRoles(
        client=bool(roles.get("client")),
        supplier=bool(roles.get("supplier")),
        manufacturer=bool(roles.get("manufacturer")),
        partner=bool(roles.get("partner")),
        organization=bool(roles.get("organization")),
    )


class PartnerHintOut(BaseModel):
    """Ответ «уже на пути партнёра?» по почте, ИНН или названию (PARTNER-GUARD)."""

    model_config = ConfigDict(extra="forbid")
    partner_hint: PartnerHint | None = None


async def ask_partner_hint(
    authed: Authed, *, email: str | None = None, inn: str | None = None, name: str | None = None
) -> PartnerHint | None:
    """Решает ERP: компании и открытые заявки (в том числе без компании) по почте, ИНН, названию."""
    wanted = {"email": email, "inn": inn, "name": name}
    params = {k: v.strip() for k, v in wanted.items() if v and v.strip()}
    if not params:
        return None
    data = await ErpCompany(authed.call).data(
        "GET", "parties/organizations/partner-hint/", params=params
    )
    return partner_hint_of(data if isinstance(data, dict) else {})


def partner_hint_of(row: dict[str, Any]) -> PartnerHint | None:
    """`partner_hint` строки ERP; незнакомое значение — как «нет» (терпимый читатель)."""
    hint = row.get("partner_hint")
    return hint if hint in ("application", "partner", "supplier") else None


def to_pick(row: dict[str, Any]) -> CounterpartyPick:
    client = row.get("crm_client_id")
    return CounterpartyPick(
        id=str(row["id"]),
        name=str(row.get("name") or ""),
        inn=_text(row.get("inn")),
        country=_text(row.get("country")),
        roles=_roles(row.get("roles")),
        crm_client_id=client if isinstance(client, int) else None,
        email=_text(row.get("email")),
        logo_url=company_logo_url(row.get("id"), row.get("logo_version")),
        partner_hint=partner_hint_of(row),
    )


@router.get(
    "/people/partner-hint",
    response_model=PartnerHintOut,
    operation_id="getPartnerHint",
)
async def get_partner_hint(
    authed: PickerReader,
    email: Annotated[str | None, Query(max_length=255)] = None,
    inn: Annotated[str | None, Query(max_length=32)] = None,
    name: Annotated[str | None, Query(max_length=255)] = None,
) -> PartnerHintOut:
    """Человек или компания уже на пути партнёра (заявка, приглашён, поставщик)? Нет — `null`."""
    hint = await ask_partner_hint(authed, email=email, inn=inn, name=name)
    return PartnerHintOut(partner_hint=hint)


@router.get(
    "/people/counterparties",
    response_model=CounterpartyPickList,
    operation_id="searchCounterparties",
)
async def search_counterparties(
    authed: PickerReader,
    q: Annotated[str | None, Query(max_length=100)] = None,
    role: PickerRole | None = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
    test: Annotated[
        Literal["only", "all"] | None,
        Query(description="ТЕСТ-1: без параметра тестовых нет; only — только они; all — все"),
    ] = None,
    only_role: Annotated[
        bool,
        Query(description="Со `role`: только с ролью; `partner` — как «Контрагенты → Партнёры»"),
    ] = False,
) -> CounterpartyPickList:
    """Название или точный ИНН; `role` поднимает компании с ролью, остальных не скрывает,
    а с `only_role` — оставляет только их."""
    wanted = {"q": (q or "").strip(), "role": role, "limit": limit, "test": test}
    if only_role and role:
        wanted["only_role"] = "true"
    params = {k: v for k, v in wanted.items() if v not in (None, "")}
    data = await ErpCompany(authed.call).data("GET", "parties/organizations/", params=params)
    return CounterpartyPickList(
        items=[to_pick(row) for row in rows_of(data) if "id" in row and row.get("name")]
    )


@router.post(
    "/people/counterparties",
    response_model=CounterpartyPick,
    status_code=status.HTTP_201_CREATED,
    operation_id="createCounterparty",
)
async def create_counterparty(authed: PickerWriter, body: CounterpartyPickIn) -> CounterpartyPick:
    """Строка «завести» поля выбора. Дубль по ИНН — 409 с `details.existing_id`."""
    sent: dict[str, Any] = {"name": body.name, "role": body.role}
    if body.inn:
        sent["tin"] = body.inn
    if body.country_id is not None:
        sent["country_id"] = body.country_id
    if body.address:
        sent["legal_address"] = body.address
    try:
        card = await ErpCompany(authed.call).data("POST", "parties/organizations/", json=sent)
    except PlatformError as exc:
        _normalise_existing(exc)
        raise
    return to_pick(card)


def _normalise_existing(exc: PlatformError) -> None:
    """Дубль по ИНН: строка выбора уже существующей компании — в `details.existing`.

    Компания без роли поиску и карточке ERP не видна, поэтому строку кладёт сама ERP в тело отказа;
    здесь она приводится к виду строки выбора. Строки нет — остаётся только `existing_id`.
    """
    details = exc.body.details or {}
    row = details.get("existing")
    if exc.status_code != 409 or details.get("reason") != "company_exists" or row is None:
        return
    if isinstance(row, dict) and row.get("name"):
        details["existing"] = to_pick(row).model_dump()
    else:
        details.pop("existing")


@router.get(
    "/people/counterparties/{id}/people",
    response_model=CounterpartyPersonPickList,
    operation_id="listCounterpartyPickerPeople",
)
async def counterparty_picker_people(
    id: CompanyId, authed: PickerReader
) -> CounterpartyPersonPickList:
    """Поле выбора человека компании: имя, должность и почта; телефон — только через «Люди»."""
    data = await ErpCompany(authed.call).data("GET", f"parties/organizations/{id}/people/")
    return CounterpartyPersonPickList(
        items=[
            CounterpartyPersonPick(
                id=str(row["id"]),
                name=str(row.get("name") or ""),
                position=_text(row.get("position")),
                email=_text(row.get("email")),
                is_primary=bool(row.get("is_primary")),
                photo_url=contact_photo_url(row.get("id"), row.get("photo_version")),
            )
            for row in rows_of(data)
            if "id" in row
        ]
    )


class ContactRightIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    can_act: bool


class ContactRight(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    can_act: bool


@router.patch(
    "/people/contacts/{id}/cabinet-right",
    response_model=ContactRight,
    operation_id="setContactCabinetRight",
)
async def set_contact_cabinet_right(
    id: ContactId, body: ContactRightIn, authed: RequisitesWriter
) -> ContactRight:
    """«Может подтверждать» контакта клиента (КЛИЕНТ-1): право — как на реквизиты (ERP
    `deal.manage`, `supply.manage`); проверку и запись в журнал делает ERP."""
    raw = await ErpCompany(authed.call).data(
        "PATCH", f"parties/people/{id}/cabinet-right/", json={"can_act": body.can_act}
    )
    row: dict[str, Any] = raw if isinstance(raw, dict) else {}
    return ContactRight(id=str(row.get("id", id)), can_act=bool(row.get("can_act", body.can_act)))


class ContactEditIn(BaseModel):
    """Изменённые поля контакта клиента; пустая строка очищает поле, не пришедшее — не меняется."""

    model_config = ConfigDict(extra="forbid")
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=50)
    position: str | None = Field(default=None, max_length=255)
    is_primary: bool | None = Field(
        default=None,
        description="Сделать контакт «главным» (получатель КП без контакта сделки); он один.",
    )


class ContactEdited(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    position: str | None
    is_primary: bool = False
    has_email: bool
    has_phone: bool


def _taken() -> PlatformError:
    return PlatformError(
        "CONFLICT",
        "Этот адрес уже у другого контакта.",
        status_code=status.HTTP_409_CONFLICT,
        details={"reason": "contact_exists", "fields": ["email"]},
    )


#: Longest phone CRM's PUT takes (`ContactIn.phone` of crm.yaml); ERP keeps up to 50
_CRM_PHONE_MAX = 32


def _phone_for_crm(row: dict[str, Any], changes: dict[str, Any]) -> Any:
    """An unedited phone goes back only if CRM can take it: a longer one is ERP's, shown by CRM,
    and CRM writes nothing from a field that is not in `edited_fields`."""
    if "phone" in changes:
        return changes["phone"]
    shown = row.get("phone_e164")
    return None if shown and len(shown) > _CRM_PHONE_MAX else shown


_ERP_REFUSED = {
    "contact_other_company": ("CONFLICT", status.HTTP_409_CONFLICT),
    "contact_refused": ("VALIDATION_FAILED", status.HTTP_422_UNPROCESSABLE_CONTENT),
}


def _failure_code(response: httpx.Response) -> str:
    try:
        return str(response.json()["details"]["failure_code"])
    except (ValueError, KeyError, TypeError):
        return ""


async def _ask_erp_to_edit(authed: Authed, id: str, changes: dict[str, Any]) -> httpx.Response:
    """Первый вызов правки: обрыв, таймаут и 502 — «учёт не отвечает», а не общий отказ."""
    try:
        return await authed.call("erp", "PATCH", f"/api/v1/parties/people/{id}/", json=changes)
    except PlatformError as exc:
        if exc.body.source == "erp" and exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            raise backend_unavailable("erp", "erp_unavailable") from exc
        raise


async def _edit_in_crm(
    authed: Authed, owner: dict[str, Any], changes: dict[str, Any]
) -> dict[str, Any]:
    """Контакт пришёл из CRM и принадлежит ей: правка идёт в CRM, в ERP она придёт по шине."""
    base = f"/api/v1/clients/{owner['crm_client_id']}/contacts"
    listed = await authed.call("crm", "GET", base)
    if listed.status_code >= 400:
        raise from_backend("crm", listed)
    row = next(
        (c for c in listed.json().get("contacts", []) if c.get("id") == owner["crm_contact_id"]),
        None,
    )
    if row is None:
        raise PlatformError(
            "NOT_FOUND", "Контакт не найден.", status_code=status.HTTP_404_NOT_FOUND, source="crm"
        )
    body = {
        "full_name": row["full_name"],
        "position": changes.get("position", row.get("position")),
        "phone": _phone_for_crm(row, changes),
        "email": changes.get("email", row.get("email")),
        "is_primary": changes.get("is_primary", row["is_primary"]),
        "note": row.get("note"),
        "telegram_identity_id": row.get("telegram_identity_id"),
        "preferred_channel": row.get("preferred_channel"),
        # Что правил сотрудник: у переданного клиента CRM отдаёт в ERP только это
        "edited_fields": [name for name in ("position", "phone", "email") if name in changes],
    }
    done = await authed.call("crm", "PUT", f"{base}/{owner['crm_contact_id']}", json=body)
    if done.status_code >= 400:
        reason = backend_reason(done)
        if reason == "email_taken":
            raise _taken()
        if reason and reason.startswith("erp_"):
            # переданный клиент: правка идёт через ERP; отказала — ничего не сохранено
            raise backend_unavailable("erp", "erp_unavailable")
        if _failure_code(done) == "contact_busy":
            # another save of this contact (or too many at once) is waiting for ERP
            raise PlatformError(
                "CONFLICT",
                "Контакт сейчас сохраняется. Повторите через несколько секунд.",
                status_code=status.HTTP_409_CONFLICT,
                source="crm",
                details={"reason": "contact_busy"},
            )
        if (refused := _failure_code(done)) in _ERP_REFUSED:
            # переданный клиент: ERP отказала по существу — это не «не отвечает»
            code, state = _ERP_REFUSED[refused]
            raise PlatformError(
                code,
                "Изменения не приняты.",
                status_code=state,
                source="erp",
                details={"reason": refused},
            )
        if reason in ("invalid_email", "invalid_phone"):
            raise PlatformError(
                "VALIDATION_FAILED",
                "Проверьте заполнение полей.",
                status_code=422,
                source="crm",
                details={"reason": reason, "fields": [reason.removeprefix("invalid_")]},
            )
        raise from_backend("crm", done)
    return body


async def _demote_crm_primaries_then_retry(
    authed: Authed, id: str, changes: dict[str, Any], refused: httpx.Response
) -> httpx.Response:
    """Прежний главный может принадлежать CRM. Порядок безопасного отказа: СНАЧАЛА CRM снимает
    отметку у своих контактов, ПОТОМ ERP отмечает нового. Упал второй шаг — главного нет нигде,
    окно КП говорит «Получатель не выбран»; тихой подмены получателя не бывает."""
    found = refused.json() if refused.content else {}
    if not isinstance(found, dict) or found.get("detail") != "PRIMARY_HELD_BY_CRM":
        return refused
    ids = [n for n in found.get("crm_contact_ids", []) if isinstance(n, int)]
    if not ids or not isinstance(found.get("crm_client_id"), int):
        return refused
    for crm_contact_id in ids:
        owner = {"crm_client_id": found["crm_client_id"], "crm_contact_id": crm_contact_id}
        await _edit_in_crm(authed, owner, {"is_primary": False})
    path = f"/api/v1/parties/people/{id}/"
    retried = await authed.call("erp", "PATCH", path, json={**changes, "crm_demoted": ids})
    again = retried.json() if retried.status_code == 409 and retried.content else {}
    held_again = isinstance(again, dict) and again.get("detail") == "PRIMARY_HELD_BY_CRM"
    if held_again and again.get("crm_contact_ids") == []:
        # Снимок CRM уже дошёл до ERP и снял отметку: главных из CRM нет, список теперь пустой
        return await authed.call("erp", "PATCH", path, json=changes)
    return retried


@router.patch(
    "/people/contacts/{id}",
    response_model=ContactEdited,
    operation_id="editCounterpartyContact",
)
async def edit_contact(
    id: ContactId, body: ContactEditIn, authed: RequisitesWriter
) -> ContactEdited:
    """КОНТ-1. e-mail, телефон, должность контакта клиента. Право, формат, занятый адрес, журнал —
    стороне владельца контакта: ERP (`deal.manage`, `supply.manage`) или CRM, если он из CRM.
    Значений в ответе нет."""
    changes = {
        k: (v.strip() if isinstance(v, str) else v)
        for k, v in body.model_dump(exclude_none=True).items()
    }
    response = await _ask_erp_to_edit(authed, id, changes)
    if response.status_code == status.HTTP_409_CONFLICT and changes.get("is_primary") is True:
        response = await _demote_crm_primaries_then_retry(authed, id, changes, response)
    if response.status_code == status.HTTP_409_CONFLICT:
        found = response.json() if response.content else {}
        if isinstance(found, dict) and found.get("detail") == "CONTACT_OWNED_BY_CRM":
            if not isinstance(found.get("crm_client_id"), int):
                raise erp_error(response)
            if changes.get("is_primary") is True:
                # Порядок безопасного отказа: СНАЧАЛА ERP снимает своих главных, ПОТОМ CRM
                released = await authed.call(
                    "erp", "POST", f"/api/v1/parties/people/{id}/release-primary/"
                )
                if released.status_code >= 400:
                    raise erp_error(released)
            row = await _edit_in_crm(authed, found, changes)
            return ContactEdited(
                id=id,
                position=_text(row.get("position")),
                is_primary=bool(row.get("is_primary")),
                has_email=bool(row.get("email")),
                has_phone=bool(row.get("phone")),
            )
    if response.status_code >= 400:
        if response.status_code == status.HTTP_409_CONFLICT and any(
            code in response.text for code in ("CONTACT_EXISTS", "CONTACT_EMAIL_AMBIGUOUS")
        ):
            # Address held by another company contact: refused on merits, field marked.
            raise _taken()
        raise erp_error(response)
    done = response.json()
    return ContactEdited(
        id=id,
        position=_text(done.get("position")),
        is_primary=bool(done.get("is_primary")),
        has_email=bool(done.get("has_email")),
        has_phone=bool(done.get("has_phone")),
    )
