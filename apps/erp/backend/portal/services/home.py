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
from finance.models import Payment, PaymentConfirmation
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
from portal.services.messages import unread_count
from sales.models import ContractRemark, DeliveryLine
from sales.models.delivery import DeliveryLineStatus
from sales.services.delivery_lines import sync_company_delivery_lines
from supply.models import PriceRequest, SupplierOrderLine

from catalog.models import SupplierOffer
from crm.constants import ContractStatusCode, DealStageCode
from crm.models import Contract, Deal, QuoteItem

# Проект закрыт или вернулся на расчёт: клиенту важнее его настоящий статус, чем истёкшая версия КП.
_DEAL_NOT_WAITING_FOR_QUOTE = (
    DealStageCode.CLOSED_WON,
    DealStageCode.CLOSED_LOST,
    DealStageCode.SOURCING,
    DealStageCode.CALCULATING,
)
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
        "count": None,
    }
    base.update(fields)
    return base


def _deal_subject(deal) -> Optional[str]:
    summary = getattr(deal, "portal_summary", None)
    return _short(summary.text if summary else deal.title)


def _sort_key(action: dict) -> tuple:
    due = action["due_date"]
    return (action["kind"] != "messages_unread", due is None, due or datetime.date.max)  # вопрос менеджера — первым


def _quote_titles(quote_ids: list[int]) -> dict[int, list[str]]:
    """Названия позиций КП одним запросом на все КП: как в проекции клиента — карточка каталога, иначе строка клиента."""
    titles: dict[int, list[str]] = {}
    items = (
        QuoteItem.objects.filter(quote_id__in=quote_ids, display_type=QuoteItem.DisplayType.ITEM, is_optional=False)
        .select_related("product")
        .order_by("quote_id", "position", "id")
    )
    for item in items:
        title = (item.product.name if item.product_id else "") or item.imported_raw_name or ""
        if title:
            titles.setdefault(item.quote_id, []).append(title)
    return titles


def _quote_actions(company, today: datetime.date) -> tuple[list[dict], list[dict]]:
    """КП на решении. Истёкшее КП — не действие (принять нельзя); оно остаётся строкой «В работе у нас» только пока оно
    последняя из видимых клиенту версий проекта, а проект не закрыт и не вернулся на расчёт: иначе настоящий статус проекта
    (поставка, расчёт новой версии, закрыто) не перекрывается устаревшей строкой."""
    from portal.views import _client_quotes

    listed = projections.prefetch_replacements(_client_quotes(company).select_related("deal__portal_summary"))
    latest: dict[int, int] = {}
    for quote in listed:
        latest[quote.deal_id] = max(latest.get(quote.deal_id, 0), quote.version)
    quotes = [quote for quote in listed if projections.portal_quote_status(quote) in ("sent", "viewed", "expired")]
    titles = _quote_titles([quote.pk for quote in quotes])
    actions, expired = [], []
    for quote in quotes:
        names = titles.get(quote.pk, [])
        if projections.portal_quote_status(quote) == "expired" or (quote.valid_until and quote.valid_until < today):
            stage = quote.deal.stage.code if quote.deal.stage_id else None
            if quote.version < latest[quote.deal_id] or stage in _DEAL_NOT_WAITING_FOR_QUOTE:
                continue
            expired.append(
                {
                    "kind": "quote",
                    "id": quote.pk,
                    "number": projections.quote_number(quote),
                    "subject": _short(names[0]) if names else _deal_subject(quote.deal),
                    "step": "quote_expired",
                    "next_date": None,
                    "_created": quote.created_at,
                }
            )
            continue
        actions.append(
            _action(
                "quote_accept",
                id=quote.pk,
                number=f"{projections.quote_number(quote)}",
                subject=_short(names[0]) if names else _deal_subject(quote.deal),
                lines_count=len(names) or None,
                amount=projections.money(quote.total_incl_vat, projections.currency_code(quote.quote_currency)),
                due_date=quote.valid_until,
                _deal=quote.deal_id,
            )
        )
    return actions, expired


def _contract_actions(company) -> tuple[list[dict], list[dict]]:
    """Договор к принятию и к подписи. Если по нему есть замечание без ответа компании, принять его нельзя
    (409 `REMARK_OPEN`): это строка «В работе у нас» («ждём ответ на ваши замечания»), а не действие. Наша подпись уже
    стоит под согласованной редакцией — действие «подпишите договор»: подписывают вне Кабинета."""
    from portal.views import _client_contracts

    visible = list(_client_contracts(company).select_related("deal__portal_summary"))
    contracts = [
        contract
        for contract in visible
        if projections.contract_status(contract) in ("sent", "signed_by_company") and not contract.client_signed_at
    ]
    open_remarks = set(
        ContractRemark.objects.filter(contract_id__in=[c.pk for c in contracts], resolution="").values_list(
            "contract_id", flat=True
        )
    )
    actions, waiting = [], []
    for contract in visible:
        if projections.contract_awaits_client_signature(contract):
            actions.append(
                _action(
                    "contract_sign",
                    id=contract.pk,
                    number=contract.number,
                    subject=_deal_subject(contract.deal),
                    _deal=contract.deal_id,
                )
            )
    for contract in contracts:
        if contract.pk in open_remarks:
            waiting.append(
                {
                    "kind": "contract",
                    "id": contract.pk,
                    "number": contract.number,
                    "subject": _deal_subject(contract.deal),
                    "step": "contract_remark",
                    "next_date": None,
                    "_created": contract.created_at,
                    "_deal": contract.deal_id,
                }
            )
            continue
        actions.append(
            _action(
                "contract_accept",
                id=contract.pk,
                number=contract.number,
                subject=_deal_subject(contract.deal),
                _deal=contract.deal_id,
            )
        )
    return actions, waiting


def _invoice_actions(company) -> tuple[list[dict], list[dict]]:
    """Счёт к оплате на остаток. Платёжка клиента на проверке закрывает свою сумму: за неё «Оплатите» не просим, счёт
    уходит в «В работе у нас» («платёжка на проверке»); при частичной платёжке действие показывает остаток."""
    from portal.views import _client_invoices

    days_by_seller: dict = {}
    invoices = [
        invoice
        for invoice in _client_invoices(company).select_related("deal__portal_summary")
        if projections.invoice_status(invoice, days_by_seller) in ("issued", "partially_paid", "overdue")
    ]
    pending: dict[int, Decimal] = {}
    unknown_sum: set[int] = set()
    ids = [i.pk for i in invoices]
    # Какой платёж закрывает какую платёжку, ERP знает только по привязке (`PaymentConfirmation.payment`, её ставит
    # `confirm_payment` с `confirmation_id`). Платёж, записанный ПОСЛЕ платёжки без привязки, сумму платёжки не называет:
    # неизвестно, покрывает ли он её. Такой счёт сумму не просит (иначе клиент заплатит лишнее или недоплатит) — он
    # остаётся «платёжка на проверке», пока бухгалтер не разберёт (QUESTIONS, CAB-HOME-1).
    linked = set(
        PaymentConfirmation.objects.filter(invoice_id__in=ids, payment__isnull=False).values_list(
            "payment_id", flat=True
        )
    )
    unlinked_payments: dict[int, list] = {}
    for payment_id, invoice_id, created in Payment.objects.filter(invoice_id__in=ids).values_list(
        "id", "invoice_id", "created_at"
    ):
        if payment_id not in linked:
            unlinked_payments.setdefault(invoice_id, []).append(created)
    ambiguous: set[int] = set()
    for invoice_id, claimed, received in PaymentConfirmation.objects.filter(
        invoice_id__in=ids, status=PaymentConfirmation.Status.PENDING
    ).values_list("invoice_id", "claimed_amount", "received_at"):
        if any(created > received for created in unlinked_payments.get(invoice_id, [])):
            ambiguous.add(invoice_id)
        if claimed is None:
            unknown_sum.add(invoice_id)
        else:
            pending[invoice_id] = pending.get(invoice_id, Decimal("0")) + Decimal(claimed)
    actions, checking = [], []
    for invoice in invoices:
        remaining = Decimal(invoice.total_incl_vat or 0) - Decimal(invoice.amount_paid or 0)
        if remaining <= 0:
            continue
        due = projections.invoice_due_date(invoice, days_by_seller)
        if (
            invoice.pk in unknown_sum
            or invoice.pk in ambiguous
            or remaining - pending.get(invoice.pk, Decimal("0")) <= 0
        ):
            checking.append(
                {
                    "kind": "invoice",
                    "id": invoice.pk,
                    "number": invoice.number,
                    "subject": _deal_subject(invoice.deal),
                    "step": "proof_checking",
                    "next_date": None,
                    "_created": invoice.created_at,
                    "_deal": invoice.deal_id,
                }
            )
            continue
        remaining -= pending.get(invoice.pk, Decimal("0"))
        actions.append(
            _action(
                "invoice_pay",
                id=invoice.pk,
                number=invoice.number,
                subject=_deal_subject(invoice.deal),
                amount=projections.money(remaining, projections.currency_code(invoice.currency)),
                due_date=due,
                _deal=invoice.deal_id,
            )
        )
    return actions, checking


def _act_actions(company) -> list[dict]:
    from portal.views import _client_acts

    return [
        _action(
            "act_accept",
            id=act.pk,
            number=act.number,
            subject=_deal_subject(act.deal),
            _deal=act.deal_id,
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
            _deal=line.deal_id,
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
                due_date=None,  # срока подтверждения в данных нет; `expected_date` — дата поставки, не срок ответа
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


def _manager_card(user) -> Optional[dict]:
    """Карточка сотрудника для клиента: живая учётная запись, не служебная; имя и рабочий телефон из данных (`None`, если нет)."""
    if user is None or not user.is_active or user.is_service:
        return None
    name = (user.get_full_name() or user.email or "").strip()
    if not name:
        return None
    return {"name": name, "phone": (user.phone or "").strip() or None}


def deal_contact(deal) -> Optional[dict]:
    """Ведущий сделки для клиента: ответственный (`assigned_to`), затем менеджер; служебные и отключённые не в счёт."""
    for user in (deal.assigned_to, deal.manager):
        card = _manager_card(user)
        if card:
            return card
    return None


def _contact(company, deals: list) -> Optional[dict]:
    """Ответственный: по отношению с партнёром, иначе ведущий последней сделки компании — в том же порядке, что на карточке
    запроса: ответственный по сделке (`assigned_to`), затем менеджер. Служебные и отключённые сотрудники не показываются.
    """
    relation = (
        CompanyRelationship.objects.filter(company=company, role=RelationshipRole.PARTNER)
        .select_related("responsible")
        .first()
    )
    if relation is not None:
        card = _manager_card(relation.responsible)
        if card:
            return card
    for deal in sorted(deals, key=lambda d: (d.created_at, d.pk), reverse=True):
        card = deal_contact(deal)
        if card:
            return card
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


def _public(item: dict) -> dict:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def build_home(company, contact, modules: list[str]) -> dict:
    """Тело ответа `Home` для компании сессии."""
    from portal.views import _requests_queryset

    allowed = set(modules)
    can_act = bool(contact.can_act)
    today = timezone.localdate()
    actions: list[dict] = []
    waiting: list[dict] = []  # дела, где от клиента сейчас ничего не нужно, но пропадать с экрана им нельзя
    for module, build in (
        ("quotes", lambda: _quote_actions(company, today)),
        ("contracts", lambda: _contract_actions(company)),
        ("invoices", lambda: _invoice_actions(company)),
    ):
        if module in allowed:
            found, held = build()
            actions += found if can_act else []
            waiting += held
    if can_act:
        if "acts" in allowed:
            actions += _act_actions(company)
        if "deliveries" in allowed:
            actions += _delivery_actions(company)
        if "my_products" in allowed:
            actions += _partner_actions(company)
        actions += _partner_application_actions(company)
    unread = unread_count(company.pk, contact.pk) if "messages" in allowed else 0
    if can_act and unread:
        actions.append(_action("messages_unread", count=unread))
    actions.sort(key=_sort_key)

    deals: list[Deal] = (
        list(_requests_queryset(company).order_by("-created_at")) if "catalog_requests" in allowed else []
    )
    # Строка проекта скрыта только там, где уже есть действие по нему; «ждём» (платёжка, замечание) настоящий статус не заменяет
    busy = {a["_deal"] for a in actions if a.get("_deal") is not None}
    work = _client_in_progress(company, deals, busy) if deals else []
    work += waiting
    if "my_products" in allowed:
        work += _partner_in_progress(company)
    work.sort(key=lambda w: (w["next_date"] is None, w["next_date"] or datetime.date.max, -w["_created"].timestamp()))

    contact_deals = list(Deal.objects.filter(company=company).select_related("manager", "assigned_to"))
    return {
        "can_act": can_act,
        "unread": unread,
        "actions": [_public(a) for a in actions],
        "in_progress": [_public(w) for w in work[:IN_PROGRESS_LIMIT]],
        "contact": _contact(company, contact_deals),
    }
