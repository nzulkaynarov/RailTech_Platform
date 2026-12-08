"""Контрагенты (КОНТР-1, контракт: tag `clients`): виды одной таблицы и счётчики.

Таблицу собирает BFF из трёх источников: клиенты CRM, партнёры каталога ERP и компании ERP без роли;
тип строки говорит ERP (роли компании). Вид (`view`), страница и счётчики считаются здесь,
а не в браузере. «Ждут решения» — отдельная очередь: заявки партнёров и смена реквизитов остаются на
своих операциях, здесь только общий счётчик. Доступ: клиенты — `crm.clients`, партнёры —
`erp.stock`.
"""

import asyncio
from collections.abc import Awaitable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query

from app.api.people_pictures import logo_urls
from app.clients.crm_proxy import CrmProxy
from app.clients.erp_company import ErpCompany
from app.crm_clients_view import CrmClientItem, client_row, recent_first
from app.crm_counterparties_view import (
    in_view,
    is_partner_only,
    paged,
    partner_rows,
    relation_of,
    roleless_rows,
)
from app.deps import Authed, require_any
from app.errors import PlatformError
from app.rbac import allows
from app.row_roles import company_role_states
from app.schemas_bank_changes import to_list as to_bank_changes
from app.schemas_counterparties import (
    CounterpartyCounts,
    CounterpartyPage,
    CounterpartyRow,
    CounterpartyView,
)
from app.schemas_crm_leads import ClientRow
from app.schemas_erp_catalog import SupplierRow, rows_of, to_supplier_page
from app.schemas_partner_applications import to_partner_applications_list

router = APIRouter(tags=["clients"])

API = "/api/v1"
Reader = Annotated[Authed, Depends(require_any(("crm.clients", "read"), ("erp.stock", "read")))]
TestScope = Literal["only", "all"] | None
SUPPLIER_PAGE = 200
SUPPLIER_PAGES = 5  # до 1000 партнёров в одном сборе; больше — пагинация ERP и срез здесь


def _sees_clients(authed: Authed) -> bool:
    return allows(authed.access, "crm.clients", "read")


def _sees_partners(authed: Authed) -> bool:
    return allows(authed.access, "erp.stock", "read")


def allowed_views(authed: Authed) -> list[CounterpartyView]:
    """«Все» и «Клиенты» — тем, кто видит клиентов; «Партнёры» — снабжению; остальное — обоим."""
    views: list[CounterpartyView] = []
    if _sees_clients(authed):
        views += ["all", "clients"]
    if _sees_partners(authed):
        views.append("partners")
    return [*views, "do_not_work", "test"]


async def _clients(authed: Authed, q: str, test: TestScope) -> list[ClientRow]:
    params: dict[str, str] = {}
    if q:
        params["q"] = q
    if test:
        params["test"] = test
    items = await CrmProxy(authed.call).get_list(
        CrmClientItem, f"{API}/clients", params=params or None
    )
    ids = [i.erp_company_id for i in items if i.erp_company_id]
    roles = await company_role_states(authed, ids)
    rows = [
        client_row(i).model_copy(
            update={
                "company_id": str(i.erp_company_id) if i.erp_company_id else None,
                "roles": roles.get(i.erp_company_id or 0),
            }
        )
        for i in items
    ]
    return recent_first(rows)


async def _suppliers(authed: Authed, q: str, test: TestScope) -> list[SupplierRow]:
    erp = ErpCompany(authed.call)
    out: list[SupplierRow] = []
    for page in range(1, SUPPLIER_PAGES + 1):
        params: dict[str, Any] = {"page": page, "page_size": SUPPLIER_PAGE}
        if q:
            params["q"] = q
        if test:
            params["test"] = test
        data = await erp.data("GET", "catalog/suppliers/", params=params)
        rows = to_supplier_page(data, page, SUPPLIER_PAGE).items
        out += rows
        if len(rows) < SUPPLIER_PAGE:
            break
    return out


async def _organizations(authed: Authed, q: str, test: TestScope) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"role": "organization", "limit": 20}
    if q:
        params["q"] = q
    if test:
        params["test"] = test
    data = await ErpCompany(authed.call).data("GET", "parties/organizations/", params=params)
    return rows_of(data)


async def _tolerant[T](coro: Awaitable[T], fallback: T) -> T:
    """Дополнительный источник не ответил — строки без него, а не пустая таблица."""
    try:
        return await coro
    except PlatformError:
        return fallback


async def _skipped[T](value: T) -> T:
    return value


async def build_rows(authed: Authed, q: str, test: TestScope) -> list[CounterpartyRow]:
    """Одна таблица: клиенты (недавно активные первыми), затем партнёры, затем компании без роли."""
    sees_clients = _sees_clients(authed)
    sees_partners = _sees_partners(authed)
    no_clients: list[ClientRow] = []
    no_suppliers: list[SupplierRow] = []
    # Без клиентов CRM каталог — главный источник, его сбой виден; клиентскому читателю — нет
    suppliers_job = _suppliers(authed, q, test) if sees_partners else _skipped(no_suppliers)
    clients, suppliers, orgs = await asyncio.gather(
        _clients(authed, q, test) if sees_clients else _skipped(no_clients),
        _tolerant(suppliers_job, no_suppliers) if sees_clients else suppliers_job,
        _tolerant(_organizations(authed, q, test), []),
    )
    partners = partner_rows(suppliers, clients)
    terms = {r.id: t for r, t in partners}
    known = {c.company_id for c in clients if c.company_id} | {s.id for s in suppliers}
    roleless = roleless_rows(orgs, known)
    partner_inns = {s.tin for s in suppliers if s.tin}
    rows: list[CounterpartyRow] = []
    for row in [*clients, *(r for r, _ in partners), *roleless]:
        rows.append(
            CounterpartyRow(
                **row.model_dump(),
                relation=relation_of(row, partner_inns),
                price_terms=terms.get(row.id) if is_partner_only(row) else None,
            )
        )
    return rows


@router.get(
    "/crm/counterparties",
    response_model=CounterpartyPage,
    operation_id="listCounterparties",
)
async def list_counterparties(
    authed: Reader,
    view: CounterpartyView = "all",
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> CounterpartyPage:
    if view not in allowed_views(authed):
        raise PlatformError("FORBIDDEN", "Недостаточно прав.", status_code=403)
    rows = await build_rows(authed, (q or "").strip(), "only" if view == "test" else None)
    chosen = [r for r in rows if in_view(r, view)]
    shown = paged(chosen, page, page_size)
    logos = await logo_urls(authed, [int(r.company_id) for r in shown if r.company_id])
    items = [
        r.model_copy(update={"logo_url": logos.get(int(r.company_id))}) if r.company_id else r
        for r in shown
    ]
    return CounterpartyPage(
        items=items, total=len(chosen), page=page, page_size=page_size, view=view
    )


async def waiting_count(authed: Authed) -> int | None:
    """Заявки партнёров и смена реквизитов, ждущие решения; `None` — обе очереди закрыты."""
    sees_applications = _sees_partners(authed) or allows(authed.access, "eds.visa.legal", "read")
    sees_bank = allows(authed.access, "eds.payments", "read")
    if not (sees_applications or sees_bank):
        return None
    erp = ErpCompany(authed.call)

    async def applications() -> int:
        if not sees_applications:
            return 0
        raw = await erp.data("GET", "catalog/partner-applications/", params={"status": "submitted"})
        return to_partner_applications_list(raw).pending_count

    async def bank() -> int:
        if not sees_bank:
            return 0
        raw = await erp.data("GET", "finance/bank-changes/", params={"status": "pending"})
        return to_bank_changes(raw).pending_count

    first, second = await asyncio.gather(_tolerant(applications(), 0), _tolerant(bank(), 0))
    return first + second


@router.get(
    "/crm/counterparties/counts",
    response_model=CounterpartyCounts,
    operation_id="getCounterpartyCounts",
)
async def counterparty_counts(authed: Reader) -> CounterpartyCounts:
    views = allowed_views(authed)
    rows, test_rows, waiting = await asyncio.gather(
        build_rows(authed, "", None),
        build_rows(authed, "", "only"),
        waiting_count(authed),
    )

    def count(view: CounterpartyView, source: list[CounterpartyRow]) -> int | None:
        return sum(1 for r in source if in_view(r, view)) if view in views else None

    return CounterpartyCounts(
        all=count("all", rows),
        clients=count("clients", rows),
        partners=count("partners", rows),
        do_not_work=count("do_not_work", rows),
        test=count("test", test_rows),
        waiting=waiting,
    )
