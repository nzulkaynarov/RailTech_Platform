"""Контрагенты (КОНТР-1): одна таблица из клиентов CRM, партнёров каталога и компаний без роли.

Чистые функции без сети: источники читает `api/crm_counterparties.py`, здесь — тип строки по ролям
ERP, вид таблицы, порядок и страница."""

from collections.abc import Iterable, Mapping
from typing import Any

from app.schemas_counterparties import (
    CounterpartyRelation,
    CounterpartyRow,
    CounterpartyView,
    PriceTerms,
)
from app.schemas_crm_leads import ClientRow
from app.schemas_erp_catalog import SupplierRow

# Виды таблицы; «Ждут решения» — отдельная очередь, у неё свой счётчик и свои панели
VIEWS: tuple[CounterpartyView, ...] = ("all", "clients", "partners", "do_not_work", "test")


def is_partner_only(row: ClientRow) -> bool:
    """Партнёр без клиента CRM: отрицательный id отличает его от клиента."""
    return row.id < 0


def relation_of(row: ClientRow, partner_inns: set[str]) -> CounterpartyRelation:
    """Тип в списке говорит ERP (роли компании), а не то, откуда пришла строка."""
    if is_partner_only(row) and row.roles == []:
        return "none"
    if is_partner_only(row):
        return "partner"
    if row.roles is not None:
        client = any(r.role == "client" for r in row.roles)
        partner = any(r.role == "partner" for r in row.roles)
        if client and partner:
            return "both"
        return "client" if client else "partner" if partner else "none"
    return "both" if row.inn and row.inn in partner_inns else "client"


def partner_rows(
    suppliers: Iterable[SupplierRow], clients: list[ClientRow]
) -> list[tuple[ClientRow, PriceTerms]]:
    """Партнёры каталога, которых нет среди клиентов (по компании ERP и по ИНН)."""
    client_inns = {c.inn for c in clients if c.inn}
    client_companies = {c.company_id for c in clients if c.company_id}
    out: list[tuple[ClientRow, PriceTerms]] = []
    for s in suppliers:
        if s.id in client_companies or (s.tin and s.tin in client_inns):
            continue
        row = ClientRow(
            id=-int(s.id),
            name=s.name,
            inn=s.tin or None,
            in_erp=True,
            open_requests=0,
            last_activity_at=None,
            handoff_status=None,
            do_not_work=s.do_not_work,
        )
        out.append(
            (row, PriceTerms(expired_count=s.expired_count, expiring_count=s.expiring_count))
        )
    return out


def roleless_rows(
    organizations: Iterable[Mapping[str, Any]], known_companies: set[str]
) -> list[ClientRow]:
    """Компании без роли (завели письмом или мастером): в списке с типом «Роль не указана»."""
    out: list[ClientRow] = []
    for org in organizations:
        roles = org.get("roles")
        flags: Mapping[str, Any] = roles if isinstance(roles, Mapping) else {}
        has_role = any(flags.get(k) for k in ("client", "partner", "supplier", "manufacturer"))
        ident = str(org.get("id", ""))
        if not ident.isdigit() or ident in known_companies or has_role:
            continue
        out.append(
            ClientRow(
                id=-int(ident),
                name=str(org.get("name") or ""),
                inn=str(org["inn"]) if org.get("inn") else None,
                in_erp=True,
                open_requests=0,
                last_activity_at=None,
                handoff_status=None,
                do_not_work=False,
                roles=[],
            )
        )
    return out


def in_view(row: CounterpartyRow, view: CounterpartyView) -> bool:
    if view == "clients":
        return row.relation in ("client", "both")
    if view == "partners":
        return row.relation in ("partner", "both")
    if view == "do_not_work":
        return row.do_not_work
    return True  # «Все» и «Тестовые» (источники уже отобраны по `test`)


def paged[T](rows: list[T], page: int, page_size: int) -> list[T]:
    start = (page - 1) * page_size
    return rows[start : start + page_size]
