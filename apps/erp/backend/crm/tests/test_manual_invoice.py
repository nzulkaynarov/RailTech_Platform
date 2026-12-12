"""G2 — manual invoice «from scratch» (no signed contract).

create_manual_invoice raises a DRAFT invoice on a deal WITHOUT a contract (Odoo / МойСклад
«invoice without contract»; contract=None). Lines import from an active КП (same billable
projection as the contract path) and/or a manual list. Money follows the PRESENTATION currency
(quote_currency), never a line's frozen COST currency (the B1 bug). The DRAFT is hidden from the
buyer and from an outsider, visible to own-company staff; then the existing issue/cancel
lifecycle takes over and payment still rejects a DRAFT.

Self-contained fixtures (tests run --nomigrations, so every lookup code is seeded here).
"""

from datetime import date
from decimal import Decimal

import pytest

from accounts.models import Company, CompanyMember, CompanyType, CustomUser, WorkspaceRole
from accounts.testing import make_cashier
from accounts.tests.requisites import ready_for_invoices
from crm.models import Deal, DealStage, Invoice, InvoiceStatus, Quote, QuoteItem, QuoteStatus
from crm.services import create_manual_invoice
from crm.services.billing import record_payment
from crm.services.invoice_lifecycle import cancel_invoice, issue_invoice
from crm.views.billing import _seller_side_q
from master_data.models import Currency


@pytest.fixture
def scenario(db):
    DealStage.objects.get_or_create(code="DRAFT", defaults={"name": "DRAFT", "sort_order": 10})
    QuoteStatus.objects.get_or_create(code="SENT", defaults={"name": "SENT", "sort_order": 20})
    CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Client", "sort_order": 10})
    CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier", "sort_order": 20})
    WorkspaceRole.objects.get_or_create(code="OWNER", defaults={"name": "Owner", "sort_order": 10})
    for code in ("DRAFT", "ISSUED", "PARTIAL", "PAID", "CANCELLED"):
        InvoiceStatus.objects.get_or_create(code=code, defaults={"name": code, "sort_order": 10})
    uzs = Currency.objects.get_or_create(code="UZS", defaults={"name": "Sum", "symbol": "сум", "sort_order": 1})[0]
    usd = Currency.objects.get_or_create(code="USD", defaults={"name": "Dollar", "symbol": "$", "sort_order": 2})[0]

    def _seller(name, inn):
        # O3: продавец с платёжными реквизитами — иначе `issue_invoice` не выпустит счёт (он неоплатен).
        co = Company.objects.create(name=name, inn=inn)
        ready_for_invoices(co)
        co.types.add(CompanyType.objects.get(code="SUPPLIER"))
        user = CustomUser.objects.create_user(email=f"{inn}@s.test", username=f"{inn}@s.test", password="pw")
        CompanyMember.objects.create(
            user=user, company=co, role=WorkspaceRole.objects.get(code="OWNER"), is_active=True, can_sell=True
        )
        return co, user

    seller, seller_user = _seller("Seller A", "3000000001")
    # Посторонний — участник другой (клиентской) компании: не сотрудник, документов бэк-офиса не видит.
    outsider_co = Company.objects.create(name="Outsider LLC", inn="3000000002")
    outsider_co.types.add(CompanyType.objects.get(code="CLIENT"))
    outsider_user = CustomUser.objects.create_user(email="out@o.test", username="out@o.test", password="pw")
    CompanyMember.objects.create(
        user=outsider_user, company=outsider_co, role=WorkspaceRole.objects.get(code="OWNER"), is_active=True
    )

    # O3: продавец с платёжными реквизитами — иначе `issue_invoice` не выпустит счёт (он неоплатен).
    buyer = Company.objects.create(name="Buyer LLC", inn="6600000001")
    ready_for_invoices(buyer)
    buyer.types.add(CompanyType.objects.get(code="CLIENT"))
    buyer_user = CustomUser.objects.create_user(email="buyer@b.test", username="buyer@b.test", password="pw")
    CompanyMember.objects.create(
        user=buyer_user, company=buyer, role=WorkspaceRole.objects.get(code="OWNER"), is_active=True
    )

    deal = Deal.objects.create(title="Deal", company=buyer, stage=DealStage.objects.get(code="DRAFT"))

    # КП owned by A, PRESENTATION currency UZS, a line whose COST currency is USD (the B1 trap).
    quote = Quote.objects.create(
        deal=deal,
        version=1,
        status=QuoteStatus.objects.get(code="SENT"),
        prepared_by=seller_user,
        seller_company=seller,
        quote_currency=uzs,
        vat_rate=Decimal("12.00"),
        subtotal_excl_vat=Decimal("1000000.00"),
        vat_amount=Decimal("120000.00"),
        total_incl_vat=Decimal("1120000.00"),
    )
    QuoteItem.objects.create(
        quote=quote,
        display_type="ITEM",
        frozen_base_price=Decimal("500000.00"),
        frozen_currency=usd,
        quantity=2,
        imported_raw_name="rail-part",
    )
    quote.refresh_from_db()

    # A second deal without a КП — the pure-manual счёт path.
    solo_deal = Deal.objects.create(title="Solo deal", company=buyer, stage=DealStage.objects.get(code="DRAFT"))

    return {
        "deal": deal,
        "solo_deal": solo_deal,
        "quote": quote,
        "seller": seller,
        "seller_user": seller_user,
        "outsider_user": outsider_user,
        "buyer_user": buyer_user,
        "uzs": uzs,
        "usd": usd,
    }


@pytest.mark.django_db
def test_manual_invoice_created_draft_no_contract(scenario):
    invoice, err = create_manual_invoice(
        scenario["deal"].id, scenario["seller_user"], source_quote_id=scenario["quote"].id
    )
    assert err is None
    assert invoice.contract_id is None
    assert invoice.status_code == "DRAFT"
    assert invoice.deal_id == scenario["deal"].id
    assert invoice.number


@pytest.mark.django_db
def test_manual_invoice_currency_is_presentation_not_cost(scenario):
    invoice, err = create_manual_invoice(
        scenario["deal"].id, scenario["seller_user"], source_quote_id=scenario["quote"].id
    )
    assert err is None
    # Presentation currency (UZS) — NOT the line's frozen COST currency (USD). This is the B1 guard.
    assert invoice.currency_id == scenario["uzs"].id
    assert invoice.currency_id != scenario["usd"].id
    quote_item = scenario["quote"].items.first()
    assert invoice.currency_id != quote_item.frozen_currency_id


@pytest.mark.django_db
def test_manual_invoice_lines_match_billable_projection(scenario):
    invoice, err = create_manual_invoice(
        scenario["deal"].id, scenario["seller_user"], source_quote_id=scenario["quote"].id
    )
    assert err is None
    billable = list(scenario["quote"].items.billable())
    assert invoice.items.count() == len(billable) == 1
    line = invoice.items.first()
    quote_item = billable[0]
    assert line.source_quote_item_id == quote_item.id
    assert line.quantity == quote_item.quantity
    assert line.unit_price_excl_vat == quote_item.final_price_excl_vat
    # Header totals mirror the КП header (presentation currency).
    assert invoice.subtotal_excl_vat == scenario["quote"].subtotal_excl_vat
    assert invoice.total_incl_vat == scenario["quote"].total_incl_vat


@pytest.mark.django_db
def test_manual_invoice_with_manual_lines_only(scenario):
    # Pure-manual счёт (no source КП) — allowed on any deal: the seller is always the own company.
    invoice, err = create_manual_invoice(
        scenario["solo_deal"].id,
        scenario["seller_user"],
        lines=[{"description": "Доставка", "quantity": 1, "unit_price_excl_vat": "150000.00"}],
    )
    assert err is None
    assert invoice.contract_id is None
    assert invoice.items.count() == 1
    assert invoice.subtotal_excl_vat == Decimal("150000.00")
    # No source КП → the base currency of the system (never NULL, never a cost currency).
    assert invoice.currency_id == scenario["uzs"].id


@pytest.mark.django_db
def test_invoice_supplier_resolves_via_source_quote_when_no_contract(scenario):
    # D0: a manual invoice built from a КП has no contract, but the header supplier must still
    # resolve (via the item's source_quote_item → КП → seller), NOT print «—».
    from crm.services.billing import _invoice_seller_company

    invoice, err = create_manual_invoice(
        scenario["deal"].id, scenario["seller_user"], source_quote_id=scenario["quote"].id
    )
    assert err is None and invoice.contract_id is None
    supplier = _invoice_seller_company(invoice)
    assert supplier is not None
    assert supplier.id == scenario["seller"].id


@pytest.mark.django_db
def test_invoice_supplier_resolves_to_own_company_for_pure_manual(scenario):
    # D0: a pure-manual invoice (ad-hoc lines, no КП) still names the seller — the own company
    # (core.tenant.own_company_id), never «—».
    from crm.services.billing import _invoice_seller_company

    invoice, err = create_manual_invoice(
        scenario["solo_deal"].id,
        scenario["seller_user"],
        lines=[{"description": "Доставка", "quantity": 1, "unit_price_excl_vat": "150000.00"}],
    )
    assert err is None
    supplier = _invoice_seller_company(invoice)
    assert supplier is not None
    assert supplier.id == scenario["seller"].id


@pytest.mark.django_db
def test_manual_invoice_requires_a_line_source(scenario):
    invoice, err = create_manual_invoice(scenario["deal"].id, scenario["seller_user"])
    assert invoice is None
    assert err == "INVOICE_NO_LINES"


@pytest.mark.django_db
def test_draft_hidden_from_buyer_and_outsider_visible_to_staff(scenario):
    invoice, err = create_manual_invoice(
        scenario["deal"].id, scenario["seller_user"], source_quote_id=scenario["quote"].id
    )
    assert err is None

    def _seller_visible(user):
        q = _seller_side_q(user)
        if q is None:
            return set()
        return set(Invoice.objects.filter(q).values_list("pk", flat=True))

    # Own-company staff see the DRAFT.
    assert invoice.pk in _seller_visible(scenario["seller_user"])
    # An outsider (not own-company staff) must NOT see the DRAFT manual invoice.
    assert invoice.pk not in _seller_visible(scenario["outsider_user"])
    # Buyer has no seller company → the DRAFT is confined to the seller side.
    assert _seller_side_q(scenario["buyer_user"]) is None


@pytest.mark.django_db
def test_issue_cancel_lifecycle_and_payment_guard(scenario):
    invoice, err = create_manual_invoice(
        scenario["deal"].id, scenario["seller_user"], source_quote_id=scenario["quote"].id
    )
    assert err is None

    # Payment rejects a DRAFT (F1 I-1 — no zombie PAID).
    _, pay_err = record_payment(invoice.id, actor=make_cashier(), amount=Decimal("100.00"), paid_at=date(2026, 7, 1))
    assert pay_err == "INVOICE_NOT_ISSUED"

    # Issue → ISSUED (existing lifecycle, unchanged).
    issued, issue_err = issue_invoice(invoice, scenario["seller_user"])
    assert issue_err is None
    assert issued.status_code == "ISSUED"

    # Cancel a fresh manual DRAFT works too (pure-manual — allowed).
    fresh, fresh_err = create_manual_invoice(
        scenario["solo_deal"].id,
        scenario["seller_user"],
        lines=[{"description": "X", "quantity": 1, "unit_price_excl_vat": "1000.00"}],
    )
    assert fresh_err is None
    cancelled, cancel_err = cancel_invoice(fresh, scenario["seller_user"])
    assert cancel_err is None
    assert cancelled.status_code == "CANCELLED"


@pytest.mark.django_db
def test_manual_invoice_from_quote_with_charges_matches_the_quote_projection(scenario):
    """К-1: счёт «из КП» + своя строка — строки КП = клиентская проекция КП (статьи разнесены), итоги точны.

    Цена×количество строки может отличаться от суммы строки на ±0,005×кол-во (как в самом КП); итоги — точные.
    """
    from crm.models import ChargeType, QuoteCharge
    from crm.services.documents import client_projection_items

    quote = scenario["quote"]
    QuoteItem.objects.create(
        quote=quote, display_type="ITEM", frozen_base_price=Decimal("333.33"), quantity=3, imported_raw_name="second"
    )
    freight = ChargeType.objects.get_or_create(code="FREIGHT", defaults={"name": "Фрахт"})[0]
    commission = ChargeType.objects.get_or_create(code="COMMISSION", defaults={"name": "Комиссия"})[0]
    QuoteCharge.objects.create(quote=quote, charge_type=freight, amount=Decimal("5000.00"), sort_order=1)
    QuoteCharge.objects.create(quote=quote, charge_type=commission, rate_percent=Decimal("10"), sort_order=2)
    quote = Quote.objects.get(pk=quote.pk)
    assert quote.charges_total > 0

    invoice, err = create_manual_invoice(
        scenario["deal"].id,
        scenario["seller_user"],
        source_quote_id=quote.id,
        lines=[{"description": "Доставка", "quantity": 1, "unit_price_excl_vat": "150.00"}],
    )
    assert err is None
    projected = [r for r in client_projection_items(quote) if r["display_type"] == "ITEM"]
    from_quote = list(invoice.items.filter(source_quote_item__isnull=False).order_by("id"))
    assert [(i.unit_price_excl_vat, i.line_total_excl_vat) for i in from_quote] == [
        (r["final_price_excl_vat"], r["line_total"]) for r in projected
    ]
    assert sum(i.line_total_excl_vat for i in from_quote) == quote.total_excl_vat
    assert invoice.subtotal_excl_vat == quote.total_excl_vat + Decimal("150.00")
    assert sum(i.line_total_excl_vat for i in invoice.items.all()) == invoice.subtotal_excl_vat
    assert invoice.subtotal_excl_vat + invoice.vat_amount == invoice.total_incl_vat


@pytest.fixture
def tashkent_night(monkeypatch):
    """03:30 Asia/Tashkent on 2026-12-13 = 22:30 UTC on the 12th: the UTC date is «yesterday»."""
    from datetime import datetime, timezone

    moment = datetime(2026, 12, 12, 22, 30, tzinfo=timezone.utc)
    monkeypatch.setattr("django.utils.timezone.now", lambda: moment)


@pytest.mark.django_db
def test_manual_invoice_entered_due_days_win_over_seller_default(scenario, tashkent_night):
    """STAND21-FIX H1: the term the employee typed survives issuing (was always the seller's 14 days)."""
    invoice, err = create_manual_invoice(
        scenario["solo_deal"].id,
        scenario["seller_user"],
        lines=[{"description": "Услуга", "quantity": 1, "unit_price_excl_vat": "500000.00"}],
        due_days=5,
    )
    assert err is None
    issued, issue_err = issue_invoice(invoice, scenario["seller_user"])
    assert issue_err is None
    assert issued.issued_at == date(2026, 12, 13)
    assert issued.due_date == date(2026, 12, 18)
    assert (issued.due_date - issued.issued_at).days == 5


@pytest.mark.django_db
def test_manual_invoice_empty_due_days_means_seller_default(scenario, tashkent_night):
    """Empty term -> the company default (payment_terms_days, else 14), counted from the issue date."""
    seller = scenario["seller"]
    settings_row = seller.settings
    settings_row.payment_terms_days = 9
    settings_row.save(update_fields=["payment_terms_days"])
    invoice, err = create_manual_invoice(
        scenario["solo_deal"].id,
        scenario["seller_user"],
        lines=[{"description": "Услуга", "quantity": 1, "unit_price_excl_vat": "500000.00"}],
    )
    assert err is None
    issued, issue_err = issue_invoice(invoice, scenario["seller_user"])
    assert issue_err is None
    assert issued.due_date == date(2026, 12, 22)
    assert (issued.due_date - issued.issued_at).days == 9


@pytest.mark.django_db
def test_manual_invoice_draft_term_is_counted_from_the_company_day(scenario, tashkent_night):
    """The draft term (typed or default) starts on the company day even before the UTC date rolls over."""
    typed, err = create_manual_invoice(
        scenario["solo_deal"].id,
        scenario["seller_user"],
        lines=[{"description": "Услуга", "quantity": 1, "unit_price_excl_vat": "500000.00"}],
        due_days=5,
    )
    assert err is None
    assert typed.due_date == date(2026, 12, 18) and typed.due_date_is_manual


@pytest.mark.django_db
def test_overdue_counter_uses_the_company_day(scenario, tashkent_night):
    """Due on the 12th is overdue at 03:30 on the 13th in Tashkent although the UTC date is still the 12th."""
    from core.views.stats import PlatformDashboardView

    invoice, err = create_manual_invoice(
        scenario["solo_deal"].id,
        scenario["seller_user"],
        lines=[{"description": "Услуга", "quantity": 1, "unit_price_excl_vat": "500000.00"}],
    )
    assert err is None
    issued, issue_err = issue_invoice(invoice, scenario["seller_user"])
    assert issue_err is None
    Invoice.objects.filter(pk=issued.pk).update(due_date=date(2026, 12, 12))
    from datetime import datetime, timezone

    now = datetime(2026, 12, 12, 22, 30, tzinfo=timezone.utc)
    assert PlatformDashboardView._get_attention_counters(now)["overdue_invoices"] == 1


def _own_company_without_bank(scenario):
    """The seller (own company) loses its bank account — the issue gate must refuse."""
    scenario["seller"].bank_accounts.all().delete()


@pytest.mark.django_db
def test_issue_now_with_missing_requisites_leaves_no_draft_and_no_number(scenario, settings):
    # R2: refused issue = nothing created, the invoice number counter is not consumed.
    from django.db import transaction

    _own_company_without_bank(scenario)
    before = Invoice.objects.count()
    lines = [{"description": "Доставка", "quantity": 1, "unit_price_excl_vat": "150000.00"}]
    with transaction.atomic():
        invoice, err = create_manual_invoice(scenario["solo_deal"].id, scenario["seller_user"], lines=lines, issue=True)
    assert invoice is None and err == "SELLER_BANK_DETAILS_REQUIRED"
    assert Invoice.objects.count() == before


@pytest.mark.django_db
def test_issue_now_rolls_back_the_draft_when_the_issue_gate_refuses_late(scenario, monkeypatch):
    # Backstop: the pre-check passes, `issue_invoice` still refuses -> the draft and its number are undone.
    from django.db import transaction

    from crm.services import invoice_lifecycle

    monkeypatch.setattr(
        invoice_lifecycle,
        "issue_invoice",
        lambda invoice, user: (None, "SELLER_BANK_DETAILS_REQUIRED"),
    )
    before = Invoice.objects.count()
    lines = [{"description": "Доставка", "quantity": 1, "unit_price_excl_vat": "150000.00"}]
    with transaction.atomic():
        first, _ = create_manual_invoice(scenario["solo_deal"].id, scenario["seller_user"], lines=lines)
        invoice, err = create_manual_invoice(scenario["solo_deal"].id, scenario["seller_user"], lines=lines, issue=True)
        second_number = None
        if invoice:
            second_number = invoice.number
    assert invoice is None and err == "SELLER_BANK_DETAILS_REQUIRED"
    assert Invoice.objects.count() == before + 1 and second_number is None
    # The rolled-back attempt gave its number back: the next one follows the first without a gap.
    monkeypatch.undo()
    nxt, err = create_manual_invoice(scenario["solo_deal"].id, scenario["seller_user"], lines=lines)
    assert err is None
    assert int(nxt.number.rsplit("/", 1)[-1]) == int(first.number.rsplit("/", 1)[-1]) + 1


@pytest.mark.django_db
def test_issue_now_creates_and_issues_in_one_step(scenario):
    lines = [{"description": "Доставка", "quantity": 1, "unit_price_excl_vat": "150000.00"}]
    invoice, err = create_manual_invoice(scenario["solo_deal"].id, scenario["seller_user"], lines=lines, issue=True)
    assert err is None
    assert invoice.status_code == "ISSUED" and invoice.issued_at is not None
    assert invoice.currency_id == scenario["uzs"].id
