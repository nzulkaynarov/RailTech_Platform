"""Главная кабинета «Что от вас нужно» (CAB-HOME-1): один ответ — действия компании, дела в работе, ответственный.

Правила:
- только то, что есть в базе: срок, сумма, количество — `None`, если данных нет (ничего не выдумывается);
- только данные своей компании и только разделы, открытые сессии (модули, ADR-0022): нет модуля — нет и действий по нему;
- счёт — только переданный клиенту через окно «Отправка» (`client_invoices_q`, `sent_to_client_at`);
- контакт без права «действовать» не получает действий: принять и подписать за компанию он не может (WAY-2 уточнит
  «кто может» на самих страницах, главная пока такие действия не показывает).
Сами выборки (`_client_*`) — те же, что у списков портала: у главной нет второй правды о том, что видит клиент.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any, Optional

from django.utils import timezone
from parties.models import (
    CompanyRelationship,
    PartnerApplication,
    PartnerApplicationStatus,
    RelationshipRole,
    RelationshipStatus,
)
from portal import projections
from portal.services import partner_orders as orders
from portal.services import partner_products
from sales.models import DeliveryLine
from sales.models.delivery import DeliveryLineStatus
from sales.services.delivery_lines import sync_company_delivery_lines
from supply.models import PriceRequest, SupplierOrderLine

from catalog.models import SupplierOffer
from crm.constants import ContractStatusCode
from crm.models import Contract, Deal

RFQ_COMPARING_DAYS = 30  # ответ на запрос цены считается «на сравнении» месяц, потом строка уходит
IN_PROGRESS_LIMIT = 20
SUBJECT_MAX = 120
_DELIVERY_MOVING = (DeliveryLineStatus.IN_TRANSIT, DeliveryLineStatus.READY_TO_SHIP, DeliveryLineStatus.SHIPPED)


def _qty(value) -> Optional[str]:
    """Количество без хвостовых нулей и без экспоненты: 10.000 → «10», 2.500 → «2.5»."""
    if value is None:
        return None
    return format(value.normalize(), "f")


def _short(text: Optional[str]) -> Optional[str]:
    text = " ".join((text or "").split())
    if not text:
        return None
    return text if len(text) <= SUBJECT_MAX else text[: SUBJECT_MAX - 1].rstrip() + "…"


def _action(kind: str, **fields: Any) -> dict:
    base = {
        "kind": kind,
        "id": None,
        "number": None,
        "subject": None,
        "lines_count": None,
        "amount": None,
        "quantity": None,
        "unit": None,
        "due_date": None,
        "deal_id": None,
        "count": None,
    }
    base.update(fields)
    return base


def _deal_subject(deal) -> Optional[str]:
    summary = getattr(deal, "portal_summary", None)
    return _short(summary.text if summary else deal.title)


def _sort_key(action: dict) -> tuple:
    due = action["due_date"]
    return (due is None, due or datetime.date.max)


def _quote_actions(company, today: datetime.date) -> list[dict]:
    from portal.views import _client_quotes

    result = []
    for quote in _client_quotes(company).select_related("deal__portal_summary"):
        if projections.portal_quote_status(quote) not in ("sent", "viewed"):
            continue
        if quote.valid_until and quote.valid_until < today:
            continue
        titles = [line["title"] for line in projections.quote_lines(quote) if line["kind"] == "item" and line["title"]]
        result.append(
            _action(
                "quote_accept",
                id=quote.pk,
                number=f"{projections.quote_number(quote)}",
                subject=_short(titles[0]) if titles else _deal_subject(quote.deal),
                lines_count=len(titles) or None,
                amount=projections.money(quote.total_incl_vat, projections.currency_code(quote.quote_currency)),
                due_date=quote.valid_until,
                deal_id=quote.deal_id,
            )
        )
    return result


def _contract_actions(company) -> list[dict]:
    from portal.views import _client_contracts

    result = []
    for contract in _client_contracts(company).select_related("deal__portal_summary"):
        if projections.contract_status(contract) not in ("sent", "signed_by_company") or contract.client_signed_at:
            continue
        result.append(
            _action(
                "contract_accept",
                id=contract.pk,
                number=contract.number,
                subject=_deal_subject(contract.deal),
                deal_id=contract.deal_id,
            )
        )
    return result


def _invoice_actions(company) -> list[dict]:
    from portal.views import _client_invoices

    days_by_seller: dict = {}
    result = []
    for invoice in _client_invoices(company).select_related("deal__portal_summary"):
        if projections.invoice_status(invoice, days_by_seller) not in ("issued", "partially_paid", "overdue"):
            continue
        remaining = Decimal(invoice.total_incl_vat or 0) - Decimal(invoice.amount_paid or 0)
        if remaining <= 0:
            continue
        result.append(
            _action(
                "invoice_pay",
                id=invoice.pk,
                number=invoice.number,
                subject=_deal_subject(invoice.deal),
                amount=projections.money(remaining, projections.currency_code(invoice.currency)),
                due_date=projections.invoice_due_date(invoice, days_by_seller),
                deal_id=invoice.deal_id,
            )
        )
    return result


def _act_actions(company) -> list[dict]:
    from portal.views import _client_acts

    return [
        _action(
            "act_accept",
            id=act.pk,
            number=act.number,
            subject=_deal_subject(act.deal),
            deal_id=act.deal_id,
        )
        for act in _client_acts(company).select_related("deal__portal_summary")
        if projections.act_status(act) == "issued"
    ]


def _done_deal_ids(company, deal_ids: set[int]) -> set[int]:
    """Сделки выполненных проектов: приёмка строк им не нужна (как в списке запросов, СЦ-8)."""
    from portal.views import _requests_queryset

    done = set()
    for deal in _requests_queryset(company).filter(pk__in=deal_ids):
        if projections.request_status(deal) == "closed" and projections.request_outcome(deal) == "won":
            done.add(deal.pk)
    return done


def _delivery_actions(company) -> list[dict]:
    from portal.views import _client_delivery_lines

    sync_company_delivery_lines(company)
    lines = list(
        _client_delivery_lines(company).filter(status=DeliveryLineStatus.DELIVERED).order_by("deal_id", "line_no")
    )
    if not lines:
        return []
    done = _done_deal_ids(company, {line.deal_id for line in lines})
    return [
        _action(
            "delivery_accept",
            id=line.pk,
            number=projections.deal_number(line.deal),
            subject=_short(line.title),
            quantity=_qty(line.quantity),
            unit=projections.blank_to_none(line.unit),
            due_date=None,
            deal_id=line.deal_id,
        )
        for line in lines
        if line.deal_id not in done
    ]


def _partner_application_actions(company) -> list[dict]:
    """Проект партнёрского договора ждёт согласия компании, которая ещё не партнёр (FX-1)."""
    if CompanyRelationship.objects.filter(
        company=company, role=RelationshipRole.PARTNER, status=RelationshipStatus.ACTIVE
    ).exists():
        return []
    app = PartnerApplication.objects.filter(company=company).order_by("-created_at").first()
    if app is None or app.status != PartnerApplicationStatus.CONTRACT_SENT:
        return []
    return [_action("partner_contract_accept", id=app.pk)]


def _order_first_lines(order_ids: list[int]) -> dict[int, dict]:
    """Первая позиция каждого заказа партнёру: что заказано (название, количество, единица) — для строки действия."""
    first: dict[int, dict] = {}
    for line in SupplierOrderLine.objects.filter(order_id__in=order_ids).order_by("order_id", "position", "id"):
        first.setdefault(line.order_id, {"name": line.name, "quantity": line.quantity, "unit": line.unit})
    return first


def _partner_actions(company) -> list[dict]:
    result = []
    rfqs = orders.list_partner_price_requests(company, status="sent", page=1, page_size=50)["items"]
    for rfq in rfqs:
        result.append(
            _action(
                "price_request_answer",
                id=rfq["id"],
                number=f"RFQ-{rfq['id']}",
                subject=_short(rfq["subject"]),
                lines_count=rfq["lines_count"],
            )
        )
    sent_orders = orders.list_partner_orders(company, status="sent", page=1, page_size=50)["items"]
    first_lines = _order_first_lines([order["id"] for order in sent_orders])
    for order in sent_orders:
        first = first_lines.get(order["id"])
        single = first is not None and order["lines_count"] == 1
        result.append(
            _action(
                "order_confirm",
                id=order["id"],
                number=order["number"],
                subject=_short(first["name"]) if first else None,
                quantity=_qty(first["quantity"]) if single else None,
                unit=projections.blank_to_none(first["unit"]) if single else None,
                lines_count=order["lines_count"],
                amount=(
                    {"amount": order["total_amount"], "currency": order["currency"] or projections.DEFAULT_CURRENCY}
                    if order["currency"] and Decimal(order["total_amount"]) > 0
                    else None
                ),
                due_date=order["expected_date"],
            )
        )
    attention = partner_products.offers_attention(company)
    stale = sum(attention.values())
    if stale:
        today = timezone.localdate()
        # срок есть в данных (valid_until цены): просроченная цена — её дата (в прошлом), иначе ближайшая из скоро истекающих
        offers = SupplierOffer.objects.filter(supplier=company, is_active=True, valid_until__isnull=False)
        if attention.get("expired"):
            offers = offers.filter(valid_until__lt=today)
        elif attention.get("expiring"):
            offers = offers.filter(valid_until__gte=today)
        else:
            offers = offers.none()
        nearest = offers.order_by("valid_until").values_list("valid_until", flat=True).first()
        result.append(_action("prices_update", count=stale, due_date=nearest))
    returned = partner_products.status_counts(company, partner_products.partner_cards(company)).get("returned", 0)
    if returned:
        result.append(_action("products_fix", count=returned))
    return result


def _contact(company, deals: list) -> Optional[dict]:
    """Ответственный: по отношению с партнёром, иначе менеджер последней сделки (как «Reply-To» писем кабинета)."""

    def name_of(user) -> Optional[str]:
        if user is not None and user.is_active:
            return (user.get_full_name() or user.email or "").strip() or None
        return None

    def card(user) -> dict:
        return {"name": name_of(user), "phone": (user.phone or "").strip() or None}

    relation = (
        CompanyRelationship.objects.filter(company=company, role=RelationshipRole.PARTNER)
        .select_related("responsible")
        .first()
    )
    if relation is not None:
        if name_of(relation.responsible):
            return card(relation.responsible)
    for deal in sorted(deals, key=lambda d: (d.created_at, d.pk), reverse=True):
        for user in (deal.manager, deal.assigned_to):
            if name_of(user):
                return card(user)
    return None


def _client_in_progress(company, deals: list, skip_deal_ids: set[int]) -> list[dict]:
    open_deals = [
        deal
        for deal in deals
        if deal.pk not in skip_deal_ids and projections.request_status(deal) in ("new", "in_progress")
    ]
    if not open_deals:
        return []
    ids = [deal.pk for deal in open_deals]
    contracts: dict[int, set[str]] = {}
    for deal_id, code in Contract.objects.filter(deal_id__in=ids).values_list("deal_id", "status__code"):
        contracts.setdefault(deal_id, set()).add(code)
    moving: dict[int, list[datetime.date]] = {}
    assembling: set[int] = set()
    for deal_id, status, eta in DeliveryLine.objects.filter(deal_id__in=ids).values_list("deal_id", "status", "eta"):
        if status in _DELIVERY_MOVING:
            moving.setdefault(deal_id, [])
            if eta:
                moving[deal_id].append(eta)
        elif status == DeliveryLineStatus.ASSEMBLING:
            assembling.add(deal_id)
    items = []
    for deal in open_deals:
        codes = contracts.get(deal.pk, set())
        next_date: Optional[datetime.date] = None
        if projections.request_status(deal) == "new":
            step = "received"
        elif deal.pk in moving:
            step = "delivery"
            next_date = min(moving[deal.pk]) if moving[deal.pk] else None
        elif deal.pk in assembling:
            step = "assembling"
        elif ContractStatusCode.SIGNED in codes:
            step = "executing"
        elif codes & {ContractStatusCode.PENDING_MANAGER, ContractStatusCode.ISSUED_EXTERNAL}:
            step = "contract_signing"
        else:
            step = "preparing"
        items.append(
            {
                "kind": "request",
                "id": deal.pk,
                "number": projections.request_number(deal),
                "subject": _deal_subject(deal),
                "step": step,
                "next_date": next_date,
                "_created": deal.created_at,
            }
        )
    return items


def _partner_in_progress(company) -> list[dict]:
    """Свои заказы партнёра (подтверждены, отгружены) и запросы цены, на которые он ответил и ждёт решения."""
    items = []
    confirmed = orders.list_partner_orders(company, status="confirmed", page=1, page_size=50)["items"]
    first_lines = _order_first_lines([order["id"] for order in confirmed])
    for order in confirmed:
        first = first_lines.get(order["id"])
        items.append(
            {
                "kind": "order",
                "id": order["id"],
                "number": order["number"],
                "subject": _short(first["name"]) if first else None,
                "step": "order_shipped" if order["shipped"] else "order_confirmed",
                "next_date": order["expected_date"],
                "_created": order["created_at"],
            }
        )
    today = timezone.localdate()
    since = timezone.now() - datetime.timedelta(days=RFQ_COMPARING_DAYS)
    for req in PriceRequest.objects.filter(
        supplier=company, answered_at__isnull=False, answered_at__gte=since, supplier_order__isnull=True
    ).order_by("-answered_at")[:50]:
        valid = req.answer_valid_until
        items.append(
            {
                "kind": "price_request",
                "id": req.pk,
                "number": f"RFQ-{req.pk}",
                "subject": _short(req.subject),
                "step": "rfq_comparing",
                "next_date": valid if valid and valid >= today else None,
                "_created": req.answered_at,
            }
        )
    return items


def build_home(company, contact, modules: list[str]) -> dict:
    """Тело ответа `Home` для компании сессии."""
    from portal.views import _requests_queryset

    allowed = set(modules)
    can_act = bool(contact.can_act)
    today = timezone.localdate()
    actions: list[dict] = []
    if can_act:
        if "quotes" in allowed:
            actions += _quote_actions(company, today)
        if "contracts" in allowed:
            actions += _contract_actions(company)
        if "invoices" in allowed:
            actions += _invoice_actions(company)
        if "acts" in allowed:
            actions += _act_actions(company)
        if "deliveries" in allowed:
            actions += _delivery_actions(company)
        if "my_products" in allowed:
            actions += _partner_actions(company)
        actions += _partner_application_actions(company)
    actions.sort(key=_sort_key)

    deals: list[Deal] = (
        list(_requests_queryset(company).order_by("-created_at")) if "catalog_requests" in allowed else []
    )
    with_action = {a["deal_id"] for a in actions if a["deal_id"] is not None}
    work = _client_in_progress(company, deals, with_action) if deals else []
    if "my_products" in allowed:
        work += _partner_in_progress(company)
    work.sort(key=lambda w: (w["next_date"] is None, w["next_date"] or datetime.date.max, -w["_created"].timestamp()))
    in_progress = [{k: v for k, v in w.items() if not k.startswith("_")} for w in work[:IN_PROGRESS_LIMIT]]

    contact_deals = list(Deal.objects.filter(company=company).select_related("manager", "assigned_to"))
    return {
        "can_act": can_act,
        "actions": actions,
        "in_progress": in_progress,
        "contact": _contact(company, contact_deals),
    }
