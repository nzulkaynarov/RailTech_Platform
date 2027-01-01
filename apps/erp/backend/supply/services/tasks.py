"""Supply officer's to-do list (plan 0.7, FR-6): what the «Tasks» screen shows besides overdue orders.

One row per action the officer owes, oldest first:

* ``send_order`` — a draft order to a partner (created by hand or from a project shortage) is not sent yet;
* ``partner_date_change`` — the partner asks to move the expected date of a confirmed order;
* ``receive_goods`` — the partner reported a shipment that was not received after it;
* ``partner_application`` — a partnership application waits for the contract or the approval;
* ``order_shortage`` — a project's goods are still not covered (not shipped, not reserved, not ordered): one row per project,
  the note lists «item: quantity» (СЦ-9). When free stock covers some of it, `status="reserve"` and the note lists what to
  reserve: the same rule as the card step (WAY-3). The row goes to the goods-zone assignee of the project's calculation task, and
  to every holder of `supply.manage` when nobody named can act on it (no ERP account, deactivated, no right);
* ``ship_project`` — goods reserved for a project are waiting for the shipment (СЦ-9); the same assignee rule with
  `fulfillment.manage` as the right. The project must be able to ship: a fulfillment exists or an invoice is issued
  (WAY-3);
* ``ship_project`` with ``status`` = ``in_transit`` / ``delivered`` — the goods have left, the next delivery mark is
  owed by whoever shipped, else by every holder of `fulfillment.manage` (SHIP-NEXT-1). Such a project owes nothing else
  to supply: the shipment is a fact, whatever the stock arithmetic says.

WAY-3: a draft order of a project is for the same people (goods assignee, else every `supply.manage` holder) and for its
author; a draft made by the system carries `status="auto"` and the project numbers in `note`.

Deputy: who covers whom is decided by CRM; the BFF passes the covered people's CRM ids in `covering`. A project row of a
covered assignee is returned with `acting_for`. `covering` only filters by relevance — the right to see and act is the
viewer's own.

ERP decides what is owed; the BFF only shows it. Overdue orders stay in `/stock/overdue/`.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Exists, F, Max, OuterRef, Subquery, Sum
from django.utils import timezone
from inventory.access import StockError, can_manage_fulfillment, can_manage_supply, require_staff
from inventory.services import stock
from parties import test_companies
from parties.models import PartnerApplication, PartnerApplicationStatus
from supply.models import GoodsReceiptLine, OrderStatus, SupplierOrder, SupplierOrderShipmentNotice
from supply.services import shortage

from core.quantity import qty_text

MAX_ROWS = 200

#: Draft made on quote acceptance for lines without a partner offer has no supplier yet.
NO_SUPPLIER_NAME = "Поставщик не выбран"

#: Application statuses where the next step is ours: send the contract or approve.
APPLICATION_OPEN = (PartnerApplicationStatus.SUBMITTED, PartnerApplicationStatus.CANDIDATE_AGREED)


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _order_row(order: SupplierOrder, kind: str, since, **extra: Any) -> dict:
    return {
        "kind": kind,
        "id": order.pk,
        "number": order.number,
        "supplier_name": order.supplier.name if order.supplier_id else NO_SUPPLIER_NAME,
        "since": _iso(since),
        **extra,
    }


def _goods_assignees(deal_ids: list[int]) -> dict[int, set]:
    """Project → active ERP users who are goods-zone assignees of its latest calculation task (as `visa_assignees`, but
    for all projects at once). A project whose task names nobody resolvable is absent."""
    from sales.models import CalcTask, CalcTaskAssignee

    from accounts.models import CustomUser
    from crm.models import CalcZone
    from crm.services.calc_tasks import _users_by_crm_id

    task_deal = dict(
        CalcTask.objects.filter(deal_id__in=deal_ids)
        .order_by("deal_id", "-decided_at", "-id")
        .distinct("deal_id")
        .values_list("pk", "deal_id")
    )
    rows = list(
        CalcTaskAssignee.objects.filter(task_id__in=list(task_deal), zone=CalcZone.GOODS).values_list(
            "task_id", "crm_user_id", "user_id"
        )
    )
    found = _users_by_crm_id({crm_id for _task, crm_id, user_id in rows if user_id is None})
    resolved_rows = [(task_id, user_id or found.get(crm_id)) for task_id, crm_id, user_id in rows]
    active = {
        account.pk: account
        for account in CustomUser.objects.filter(pk__in={uid for _t, uid in resolved_rows if uid}, is_active=True)
    }
    result: dict[int, set] = {}
    for task_id, user_id in resolved_rows:
        if user_id in active:
            result.setdefault(task_deal[task_id], set()).add(active[user_id])
    return result


class _Audience:
    """Who sees a project row: the named goods assignees who hold the row's right, else every holder of the right.
    The right is checked once per distinct person (a small set), not once per project. `covered` — CRM id → account id of
    the people the viewer deputises for today."""

    def __init__(self, user, right, assignees: dict[int, set], covered: dict[int, int]) -> None:
        self.user, self.right, self.assignees, self.covered = user, right, assignees, covered
        self._can: dict[int, bool] = {}

    def _holds(self, account) -> bool:
        if account.pk not in self._can:
            self._can[account.pk] = self.right(account)
        return self._can[account.pk]

    def seat(self, deal_id: int) -> tuple[bool, int | None]:
        """(is the row for the viewer, CRM id of the covered colleague when it is theirs and not the viewer's)."""
        capable = {account.pk for account in self.assignees.get(deal_id, ()) if self._holds(account)}
        if not capable or self.user.pk in capable:
            return True, None
        for crm_id, account_id in self.covered.items():
            if account_id in capable:
                return True, crm_id
        return False, None


def project_people(deal_ids: list[int], right, permission: str) -> dict[int, list]:
    """Project → the accounts a project row is for, as `_Audience` sees it: the named goods assignees who hold the right,
    else every holder of `permission` (no administrators, no service accounts)."""
    from accounts.models import CustomUser
    from crm.services.deal_notifications import permission_holder_user_ids

    named = _goods_assignees(deal_ids)
    everyone: list | None = None
    result: dict[int, list] = {}
    for deal_id in deal_ids:
        capable = [account for account in named.get(deal_id, ()) if right(account)]
        if not capable:
            if everyone is None:
                everyone = list(CustomUser.objects.filter(pk__in=permission_holder_user_ids(permission)))
            capable = everyone
        result[deal_id] = sorted(capable, key=lambda account: account.pk)
    return result


def _deals_with_execution_facts(queryset):
    """Deals with everything `stock.deal_closed_for_stock` reads, so the check makes no query per project."""
    from django.db.models import Prefetch

    from crm.models import Act, Invoice

    return queryset.select_related("stage", "company", "fulfillment__status").prefetch_related(
        Prefetch("invoices", queryset=Invoice.objects.select_related("status")),
        Prefetch("acts", queryset=Act.objects.select_related("status")),
    )


def _shortage_rows(user, covered: dict[int, int]) -> list[dict]:
    """`order_shortage`: one row per project that still has uncovered goods in its last approved quote."""
    from sales.models import Deal, Quote
    from sales.services.delivery_progress import goods_gone

    from crm.constants import QuoteStatusCode
    from crm.services.projects import PROJECT_STAGES

    quotes = list(
        test_companies.hide(
            Quote.objects.filter(deal__stage__code__in=PROJECT_STAGES, status__code=QuoteStatusCode.APPROVED),
            "deal__company",
        )
        .order_by("deal_id", "-version")
        .distinct("deal_id")
    )
    by_quote = shortage.goods_items(quote.pk for quote in quotes)
    missing = shortage.shortage_by_item([item for items in by_quote.values() for item in items])
    candidates = [quote for quote in quotes if any(item.pk in missing for item in by_quote.get(quote.pk, []))]
    if not candidates:
        return []
    deals = _deals_with_execution_facts(Deal.objects.filter(pk__in=[quote.deal_id for quote in candidates])).in_bulk()
    candidates = [
        quote
        for quote in candidates
        if not stock.deal_closed_for_stock(deals[quote.deal_id])
        and not goods_gone(getattr(deals[quote.deal_id], "fulfillment", None))
    ]
    audience = _Audience(user, can_manage_supply, _goods_assignees([quote.deal_id for quote in candidates]), covered)
    products = [item.product_id for quote in candidates for item in by_quote[quote.pk] if item.pk in missing]
    free = {pid: state.free for pid, state in stock.availability(products).items()}
    rows = []
    for quote in candidates:
        mine, acting_for = audience.seat(quote.deal_id)
        if not mine:
            continue  # somebody who can act is named for this project and it is not the viewer
        deal = deals[quote.deal_id]
        to_reserve = shortage.reservable(by_quote[quote.pk], missing, free)
        quantities = to_reserve or missing
        lines = [
            f"{item.imported_raw_name or item.product.name}: {qty_text(quantities[item.pk])}"
            for item in by_quote[quote.pk]
            if item.pk in quantities
        ]
        rows.append(
            {
                "kind": "order_shortage",
                "id": quote.deal_id,
                "number": deal.number,
                "supplier_name": "",
                "client_name": deal.company.name if deal.company_id else "",
                "since": _iso(quote.approved_at or quote.updated_at),
                "note": "; ".join(lines),
                **({"status": "reserve"} if to_reserve else {}),
                **_acting(acting_for),
            }
        )
    return rows


def _shipments(deals: list) -> dict[int, list[str]]:
    """Отгрузки проектов: по элементу на складскую отгрузку (её трек или пусто). Отгрузки со склада не было (товар ушёл
    мимо него) — одна, с накладной исполнения."""
    from inventory.models import Shipment

    found: dict[int, list[str]] = {deal.pk: [] for deal in deals}
    rows = Shipment.objects.filter(deal_id__in=list(found)).order_by("shipped_at", "id")
    for deal_id, tracking in rows.values_list("deal_id", "tracking"):
        found[deal_id].append(tracking)
    for deal in deals:
        own = deal.fulfillment.tracking_number or ""
        if len(found[deal.pk]) < 2:
            found[deal.pk] = [next(iter(found[deal.pk]), "") or own]
    return found


def _mark_rows(user, covered: dict[int, int]) -> list[dict]:
    """SHIP-NEXT-1: the goods have left and the next delivery mark is owed — `ship_project` with `status` = the mark
    (`in_transit`, then `delivered`). For whoever shipped (and their deputy); when that person is unknown or may not
    mark, for every holder of `fulfillment.manage`."""
    from sales.models import Deal
    from sales.services import delivery_progress, delivery_wait

    from crm.constants import FulfillmentStatusCode
    from crm.services.projects import PROJECT_STAGES

    queryset = test_companies.hide(
        Deal.objects.filter(
            stage__code__in=PROJECT_STAGES,
            fulfillment__status__code__in=(FulfillmentStatusCode.SHIPPED, FulfillmentStatusCode.IN_TRANSIT),
        ),
        "company",
    )
    marks = {deal: delivery_wait.next_mark(deal) for deal in _deals_with_execution_facts(queryset)}
    deals = [deal for deal, mark in marks.items() if mark]
    shippers = delivery_progress.shippers(deal.pk for deal in deals)
    shipments = _shipments(deals)
    audience = _Audience(user, can_manage_fulfillment, {pk: {account} for pk, account in shippers.items()}, covered)
    rows = []
    for deal in deals:
        mine, acting_for = audience.seat(deal.pk)
        if not mine:
            continue
        fulfillment = deal.fulfillment
        # Дело одно на проект, а отгрузок может быть несколько: накладная одной из них вводит в заблуждение
        sent = shipments[deal.pk]
        rows.append(
            {
                "kind": "ship_project",
                "id": deal.pk,
                "number": deal.number,
                "supplier_name": "",
                "client_name": deal.company.name if deal.company_id else "",
                "status": marks[deal],
                "since": _iso(fulfillment.shipped_at or fulfillment.created_at),
                "date": _iso(fulfillment.shipped_at and timezone.localtime(fulfillment.shipped_at).date()),
                "note": sent[0] or None if len(sent) == 1 else None,
                **({"shipment_count": len(sent)} if len(sent) > 1 else {}),
                **({"shipped_by_viewer": True} if shippers.get(deal.pk) == user else {}),
                **_acting(acting_for),
            }
        )
    return rows


def _shipment_rows(user, covered: dict[int, int]) -> list[dict]:
    """`ship_project`: a project that can ship (signed contract and issued invoice) with an active reservation that is not
    shipped out yet."""
    from sales.models import Deal
    from sales.services.delivery_progress import ISSUED_INVOICE_STATUSES, goods_gone

    from crm.constants import ContractStatusCode
    from crm.models import Contract, Invoice
    from crm.services.projects import PROJECT_STAGES

    invoiced = Invoice.objects.filter(deal_id=OuterRef("deal_id"), status__code__in=ISSUED_INVOICE_STATUSES)
    signed = Contract.objects.filter(deal_id=OuterRef("deal_id"), status__code=ContractStatusCode.SIGNED)
    left = {
        row["deal_id"]: row["left"]
        for row in test_companies.hide(stock.active_reservations(), "deal__company")
        .filter(
            Exists(invoiced),
            Exists(signed),
            deal__stage__code__in=PROJECT_STAGES,
        )
        .order_by()
        .values("deal_id")
        .annotate(left=Sum(F("quantity") - F("shipped_quantity")))
        .filter(left__gt=0)
    }
    if not left:
        return []
    last_receipt = {
        row["order_line__deal_id"]: row["last"]
        for row in GoodsReceiptLine.objects.filter(order_line__deal_id__in=list(left))
        .order_by()
        .values("order_line__deal_id")
        .annotate(last=Max("receipt__received_at"))
    }
    deals = [
        deal
        for deal in _deals_with_execution_facts(Deal.objects.filter(pk__in=list(left)))
        if not stock.deal_closed_for_stock(deal) and not goods_gone(getattr(deal, "fulfillment", None))
    ]
    audience = _Audience(user, can_manage_fulfillment, _goods_assignees([deal.pk for deal in deals]), covered)
    rows = []
    for deal in deals:
        mine, acting_for = audience.seat(deal.pk)
        if not mine:
            continue
        fulfillment = getattr(deal, "fulfillment", None)
        since = max(filter(None, [last_receipt.get(deal.pk), fulfillment and fulfillment.created_at]), default=None)
        rows.append(
            {
                "kind": "ship_project",
                "id": deal.pk,
                "number": deal.number,
                "supplier_name": "",
                "client_name": deal.company.name if deal.company_id else "",
                "since": _iso(since),
                "note": f"в резерве {qty_text(left[deal.pk])}",
                **_acting(acting_for),
            }
        )
    return rows


def _acting(crm_user_id: int | None) -> dict:
    return {} if crm_user_id is None else {"acting_for": crm_user_id}


def supply_tasks(user, covering: tuple[int, ...] = ()) -> list[dict]:
    """Rows of the to-do list: supply rows for a holder of `supply.manage`, shipment rows for `fulfillment.manage`;
    neither right — 403."""
    require_staff(user)
    supply, ship = can_manage_supply(user), can_manage_fulfillment(user)
    if not (supply or ship):
        raise StockError("ROLE_NOT_PERMITTED", 403)
    from crm.services.calc_tasks import _users_by_crm_id

    covered = _users_by_crm_id(covering) if covering else {}
    rows: list[dict] = []
    if supply:
        rows.extend(_supply_rows(user, covered))
        rows.extend(_shortage_rows(user, covered))
    if ship:
        rows.extend(_shipment_rows(user, covered))
        rows.extend(_mark_rows(user, covered))
    rows.sort(key=lambda row: (row["since"] or "", row["kind"], row["id"]))
    return rows[:MAX_ROWS]


def _draft_rows(user, orders, covered: dict[int, int]) -> list[dict]:
    """`send_order`: a draft of a project is for the project's goods assignee (else every holder of `supply.manage`), the
    assignee's deputy and the draft's author; a draft without a project is for every holder."""
    from sales.models import Fulfillment
    from sales.services.delivery_progress import GONE_STATUSES
    from supply.models import SupplierOrderLine

    drafts = list(orders.filter(status=OrderStatus.DRAFT).order_by("created_at", "id")[:MAX_ROWS])
    projects: dict[int, dict[int, str]] = {}
    for order_id, deal_id, number in (
        SupplierOrderLine.objects.filter(order__in=drafts, deal__isnull=False)
        .order_by("position")
        .values_list("order_id", "deal_id", "deal__number")
    ):
        projects.setdefault(order_id, {})[deal_id] = number or ""
    assignees = _goods_assignees([deal_id for deals in projects.values() for deal_id in deals])
    # товар всех проектов черновика уже у клиента: отправлять нечего, черновик остаётся документом (SHIP-NEXT-1)
    gone = set(
        Fulfillment.objects.filter(
            deal_id__in=[deal_id for deals in projects.values() for deal_id in deals], status__code__in=GONE_STATUSES
        ).values_list("deal_id", flat=True)
    )
    audience = _Audience(user, can_manage_supply, assignees, covered)
    rows = []
    for order in drafts:
        deals = projects.get(order.pk, {})
        if deals and gone.issuperset(deals):
            continue
        extra: dict[str, Any] = {}
        if deals and order.created_by_id != user.pk:
            seats = [audience.seat(deal_id) for deal_id in deals]
            if not any(mine for mine, _ in seats):
                continue
            if all(acting_for is not None for mine, acting_for in seats if mine):
                extra = _acting(next(acting_for for mine, acting_for in seats if mine))
        if order.created_by_id is None:
            extra |= {"status": "auto", "note": ", ".join(filter(None, deals.values())) or None}
        if order.supplier_id is None:
            extra["needs_supplier"] = True  # the step is choosing a supplier, not sending (ORDER-DATE-1)
        rows.append(_order_row(order, "send_order", order.created_at, **extra))
    return rows


def _supply_rows(user, covered: dict[int, int]) -> list[dict]:
    orders = test_companies.hide(SupplierOrder.objects.all(), "supplier").select_related("supplier")
    rows: list[dict] = _draft_rows(user, orders, covered)

    for order in orders.filter(status=OrderStatus.CONFIRMED, partner_requested_date__isnull=False).order_by(
        "partner_requested_at", "id"
    )[:MAX_ROWS]:
        rows.append(
            _order_row(
                order,
                "partner_date_change",
                order.partner_requested_at,
                date=_iso(order.partner_requested_date),
                note=order.partner_requested_reason or None,
            )
        )

    last_notice = SupplierOrderShipmentNotice.objects.filter(order=OuterRef("pk")).order_by("-created_at")
    shipped = (
        orders.filter(status=OrderStatus.CONFIRMED)
        .annotate(
            shipped_at=Max("shipment_notices__created_at"),
            last_receipt_at=Max("receipts__received_at"),
            shipped_doc=Subquery(last_notice.values("supplier_doc")[:1]),
        )
        .filter(shipped_at__isnull=False)
        .order_by("shipped_at", "id")
    )
    for order in shipped[:MAX_ROWS]:
        if order.last_receipt_at is not None and order.last_receipt_at >= order.shipped_at:
            continue  # the shipment was received after the partner reported it
        rows.append(_order_row(order, "receive_goods", order.shipped_at, note=order.shipped_doc or None))

    applications = test_companies.hide(
        PartnerApplication.objects.filter(status__in=APPLICATION_OPEN), "company"
    ).order_by("created_at", "id")
    for application in applications[:MAX_ROWS]:
        since = (
            application.candidate_agreed_at
            if application.status == PartnerApplicationStatus.CANDIDATE_AGREED
            else application.created_at
        )
        rows.append(
            {
                "kind": "partner_application",
                "id": application.pk,
                "number": None,
                "supplier_name": application.company_name,
                "since": _iso(since),
                "status": application.status,
            }
        )

    return rows
