"""DEALS-LIST-1: the deals list costs the same number of queries for any number of deals, and the body is unchanged."""

import datetime
import json
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from integration.tests import world as w
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from accounts.models import Contact
from catalog.models import Product, ProductImage, SupplierOffer
from crm.constants import ActStatusCode, ContractStatusCode, DealStageCode, InvoiceStatusCode, QuoteStatusCode
from crm.models import ActivityLog, CalcLine, ChargeType, Deal, QuoteCharge, QuoteItem
from crm.serializers import DealListSerializer
from crm.tests.projects_world import api, pw  # noqa: F401
from master_data.models import DeliveryBasis, UnitOfMeasure

URL = "/api/v1/crm/deals/?page_size=100"


def _product(n, supplier, *, service=False):
    uom = UnitOfMeasure.objects.get_or_create(code="PCE", defaults={"name": "Штука"})[0]
    product = Product.objects.create(name=f"Колодка {n} 100 мм", sku=f"SKU-{n}", uom=uom, manufacturer_part_number="M")
    ProductImage.objects.create(product=product, image=f"products/{n}.jpg", is_main=True)
    offer = SupplierOffer.objects.create(
        product=product,
        supplier=supplier,
        base_price=Decimal("120.00"),
        currency=w.usd(),
        valid_until=datetime.date(2030, 1, 1),
    )
    return product, offer


def _quote(deal, version, status, n, supplier):
    """A quote with the shapes the list reads: currencies, basis, lines of every kind and a charge."""
    quote = w.add_quote(deal, version, status, "5000000")
    quote.delivery_basis = DeliveryBasis.objects.get_or_create(code="DDP", defaults={"name": "DDP"})[0]
    quote.cost_currency_default = w.usd()
    quote.delivery_lead_time_days = n % 3
    quote.fx_snapshot = {"USD": "12500"}
    quote.save()
    product, offer = _product(f"{n}-{version}", supplier)
    line = QuoteItem.objects.create(
        quote=quote,
        product=product,
        offer=offer,
        quantity=2,
        unit="шт",
        frozen_base_price=Decimal("100.00"),
        frozen_currency=w.usd(),
        lead_time_days=15 + n,
        imported_raw_name="Колодка 200 мм",
    )
    CalcLine.objects.create(item=line, lead_manual=bool(n % 2))
    QuoteItem.objects.create(quote=quote, quantity=1, imported_raw_name="Свободная строка", lead_time_days=5)
    QuoteCharge.objects.create(
        quote=quote,
        charge_type=ChargeType.objects.get_or_create(code="FREIGHT", defaults={"name": "Доставка"})[0],
        amount=Decimal("1000"),
    )
    if status == QuoteStatusCode.WITHDRAWN:
        ActivityLog.objects.create(
            action="quote.withdrawn",
            event_code="quote.withdrawn",
            event_params={"reason": f"причина {n}", "by": "Сотрудник"},
            entity_type="quote",
            entity_id=quote.pk,
            deal=deal,
        )
    if status in (QuoteStatusCode.APPROVED, QuoteStatusCode.REJECTED):
        quote.client_decision_meta = {"decision": "accept", "channel": "phone", "counterparty_person": "Пётр"}
        quote.save(update_fields=["client_decision_meta"])
    return quote


def _documents(deal, quote, *, done):
    contract = w.add_contract(deal, quote, ContractStatusCode.SIGNED)
    w.add_invoice(deal, InvoiceStatusCode.PAID if done else InvoiceStatusCode.ISSUED, contract=contract)
    w.add_act(deal, ActStatusCode.SIGNED if done else ActStatusCode.ISSUED, contract=contract)


STATUSES = [
    QuoteStatusCode.WITHDRAWN,
    QuoteStatusCode.DRAFT,
    QuoteStatusCode.SENT,
    QuoteStatusCode.APPROVED,
    QuoteStatusCode.REJECTED,
]


def _deal(pw, n):  # noqa: F811
    """Deal number `n`; the first one has every feature, the rest vary."""
    client_company = None if n % 7 == 3 else pw.client if n % 2 else w.make_company(f"ООО {n}", crm_client_id=None)
    deal = w.make_deal(client_company, DealStageCode.CONTRACT_SIGNED, title=f"Поставка {n}")
    deal.manager = None if n % 4 == 2 else pw.manager
    deal.assigned_to = [pw.accountant, pw.manager, None][n % 3]  # the first one is not the viewer: rights are asked
    if client_company is not None and n % 3 != 2:
        deal.contact = Contact.objects.filter(company=client_company).first()
    deal.save()
    if n % 6 != 5:
        if n % 2:
            _quote(deal, 1, QuoteStatusCode.DRAFT, n + 100, pw.own)
        quote = _quote(deal, 2, STATUSES[n % len(STATUSES)], n, pw.own)
        if n % 3 != 1:
            _documents(deal, quote, done=n % 2 == 0)
    return deal


def _cost_viewer(pw, grant):  # noqa: F811
    grant(pw.supply, "quote.view_cost_margin", "deal.assign")
    return pw.supply


def _fetch(user):
    client = api(user)
    client.get(URL)  # warm up: lazy imports and process caches must not get into the measurement
    with CaptureQueriesContext(connection) as queries:
        response = client.get(URL)
    assert response.status_code == 200, response.content
    body = response.json()
    return (body["results"] if isinstance(body, dict) else body), list(queries.captured_queries)


def _one_by_one(user, rows):
    """The same rows serialized one deal at a time from a bare object: no prefetch, no per-response memo."""
    request = Request(APIRequestFactory().get(URL))
    request.user = user
    context = {"request": request, "include_economics": False}
    data = [DealListSerializer(Deal.objects.get(pk=row["id"]), context=context).data for row in rows]
    return json.loads(JSONRenderer().render(data))


def test_list_queries_do_not_grow_with_deals_and_body_is_unchanged(pw, grant):  # noqa: F811
    Deal.objects.filter(pk=pw.deal.pk).update(hidden_in_lists=True)  # only the deals built here are in the list
    users = {"admin": pw.admin, "employee": pw.manager, "costs": _cost_viewer(pw, grant)}
    _deal(pw, 0)
    counts = {name: len(_fetch(user)[1]) for name, user in users.items()}

    for n in range(1, 30):
        _deal(pw, n)

    for name, user in users.items():
        rows, queries = _fetch(user)
        assert len(rows) == 30
        assert len(queries) == counts[name], f"{name}: {counts[name]} -> {len(queries)}\n" + "\n".join(
            q["sql"][:200] for q in queries
        )
        assert rows == _one_by_one(user, rows)
    # the data really covers the fields the list computes
    assert {r["execution_complete"] for r in rows} == {True, False}
    assert {bool(r["active_quote"] and r["active_quote"]["withdrawn"]) for r in rows} == {True, False}
    assert {r["viewer_can_release"] for r in rows} == {True, False}
