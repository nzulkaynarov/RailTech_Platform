"""Tests for AI match-outcome telemetry (spec-remaining-2026-07-07, AI-калибровка).

Every AI fuzzy top-candidate proposed during draft-КП generation is persisted (AIMatchOutcome),
resolved by the seller's later actions (reassign / clear / send), and swept by the
`ai_match_report` command to calibrate AI_DRAFT_MATCH_CONFIDENCE on real traffic.
"""

from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from accounts.models import Company, CompanyMember, CompanyRole, CompanyType, CustomUser, WorkspaceRole
from catalog.models import Product, ProductStatus, SupplierOffer
from crm.models import AIMatchOutcome, Deal, DealStage, Quote, QuoteItem, QuoteStatus
from crm.services.ai_telemetry import finalize_outcomes_on_send
from crm.services.draft_quote import generate_draft_quote
from crm.services.quotes import reassign_quote_item_product
from master_data.models import Currency


@pytest.fixture(autouse=True)
def _disable_ai_by_default(settings):
    # Same guard as test_draft_quote.py: a stand with LITELLM_API_KEY → AI on; the fuzzy tests
    # opt back in and mock the matcher so no real model call ever fires.
    settings.AI_IMPORT_ENABLED = False


@pytest.fixture
def scene(db):
    CompanyType.objects.get_or_create(code="CLIENT", defaults={"name": "Client", "sort_order": 10})
    CompanyType.objects.get_or_create(code="SUPPLIER", defaults={"name": "Supplier", "sort_order": 20})
    usd = Currency.objects.get_or_create(code="USD", defaults={"name": "USD", "symbol": "$", "sort_order": 10})[0]
    DealStage.objects.get_or_create(code="RFQ_OPEN", defaults={"name": "RFQ", "sort_order": 10})
    draft = QuoteStatus.objects.get_or_create(code="DRAFT", defaults={"name": "Draft", "sort_order": 10})[0]

    buyer = Company.objects.create(name="Buyer", inn="1110000031")
    buyer.types.add(CompanyType.objects.get(code="CLIENT"))
    seller = Company.objects.create(name="Seller", inn="2220000031")
    seller.types.add(CompanyType.objects.get(code="SUPPLIER"))

    deal = Deal.objects.create(title="RFQ", company=buyer, stage=DealStage.objects.get(code="RFQ_OPEN"))
    # Buyer request: ONE free-text line — the AI fuzzy candidate target.
    request_quote = Quote.objects.create(deal=deal, version=1, status=draft)
    QuoteItem.objects.create(quote=request_quote, quantity=2, imported_raw_name="Тормозная колодка")

    role = CompanyRole.objects.create(company=seller, name="Менеджер", permissions=["quote.edit_pricing"])
    ws = WorkspaceRole.objects.get_or_create(code="SALES_MANAGER", defaults={"name": "SM", "sort_order": 10})[0]
    seller_user = CustomUser.objects.create_user(email="tm@s.uz", username="tm@s.uz", password="pw", is_active=True)
    CompanyMember.objects.create(
        user=seller_user, company=seller, role=ws, company_roles=[role], is_active=True, is_primary=True, can_sell=True
    )
    return locals()


def _published_product(scene, name="Тормозная колодка гребневая", priced=False):
    pub = ProductStatus.objects.get_or_create(code="PUBLISHED", defaults={"name": "Published", "sort_order": 10})[0]
    product = Product.objects.create(name=name, status=pub)
    if priced:
        SupplierOffer.objects.create(
            product=product,
            supplier=scene["seller"],
            base_price=Decimal("15.00"),
            currency=scene["usd"],
            in_stock_lead_time_days=7,
        )
    return product


def _fake_match(product, confidence):
    def _inner(lines, domain_code=None, top_k=3, user=None):
        return [
            {
                "line_index": 0,
                "name_canonical": "",
                "candidates": [
                    {"product_id": product.id, "name": product.name, "sku": "", "confidence": confidence, "reason": "x"}
                ],
            }
        ]

    return _inner


def _draft_with_candidate(scene, settings, monkeypatch, confidence):
    product = _published_product(scene)
    settings.AI_IMPORT_ENABLED = True
    settings.AI_DRAFT_MATCH_CONFIDENCE = 0.9
    monkeypatch.setattr("ai.services.matching.match_lines_to_catalog", _fake_match(product, confidence))
    quote, err, _ = generate_draft_quote(scene["deal"].id, scene["seller_user"])
    assert err is None
    return quote, product


# ── recording at draft time ─────────────────────────────────────────────────


def test_draft_records_bound_outcome(scene, settings, monkeypatch):
    """An auto-bound fuzzy candidate (confidence ≥ threshold) persists a full telemetry row."""
    quote, product = _draft_with_candidate(scene, settings, monkeypatch, 0.95)
    outcome = AIMatchOutcome.objects.get()
    assert outcome.quote_id == quote.id
    assert outcome.quote_item_id == quote.items.get(imported_raw_name="Тормозная колодка").id
    assert outcome.seller_company_id == scene["seller"].id
    assert outcome.candidate_product_id == product.id
    assert outcome.confidence == Decimal("0.950")
    assert outcome.threshold_used == Decimal("0.900")
    assert outcome.auto_bound is True
    assert outcome.final_product_id == product.id  # bound → the draft line carries the candidate
    assert outcome.resolution == AIMatchOutcome.RESOLUTION_PENDING
    assert outcome.line_raw == "Тормозная колодка"


def test_draft_records_below_threshold_outcome(scene, settings, monkeypatch):
    """A below-threshold candidate is NOT bound but IS recorded — the calibration signal for
    lower thresholds."""
    quote, product = _draft_with_candidate(scene, settings, monkeypatch, 0.5)
    assert quote.items.get(imported_raw_name="Тормозная колодка").product_id is None
    outcome = AIMatchOutcome.objects.get()
    assert outcome.auto_bound is False
    assert outcome.candidate_product_id == product.id
    assert outcome.final_product_id is None
    assert outcome.resolution == AIMatchOutcome.RESOLUTION_PENDING


def test_no_outcomes_when_ai_disabled(scene):
    quote, err, _ = generate_draft_quote(scene["deal"].id, scene["seller_user"])
    assert err is None
    assert AIMatchOutcome.objects.count() == 0


# ── resolution by seller actions ────────────────────────────────────────────


def test_reassign_to_other_product_resolves_reassigned(scene, settings, monkeypatch):
    quote, _product = _draft_with_candidate(scene, settings, monkeypatch, 0.95)
    other = _published_product(scene, name="Колодка другая")
    item = quote.items.get(imported_raw_name="Тормозная колодка")
    _, err = reassign_quote_item_product(item.id, scene["seller_user"], other.id)
    assert err is None
    outcome = AIMatchOutcome.objects.get()
    assert outcome.resolution == AIMatchOutcome.RESOLUTION_REASSIGNED
    assert outcome.final_product_id == other.id
    assert outcome.resolved_at is not None


def test_reassign_clear_resolves_cleared(scene, settings, monkeypatch):
    quote, _product = _draft_with_candidate(scene, settings, monkeypatch, 0.95)
    item = quote.items.get(imported_raw_name="Тормозная колодка")
    _, err = reassign_quote_item_product(item.id, scene["seller_user"], None)
    assert err is None
    outcome = AIMatchOutcome.objects.get()
    assert outcome.resolution == AIMatchOutcome.RESOLUTION_CLEARED
    assert outcome.final_product_id is None


def test_manual_bind_of_unbound_line_resolves_manual(scene, settings, monkeypatch):
    """The seller manually binding a line the AI left unbound is the 'AI was right but shy'
    signal when the picked product equals the candidate."""
    quote, product = _draft_with_candidate(scene, settings, monkeypatch, 0.5)
    item = quote.items.get(imported_raw_name="Тормозная колодка")
    _, err = reassign_quote_item_product(item.id, scene["seller_user"], product.id)
    assert err is None
    outcome = AIMatchOutcome.objects.get()
    assert outcome.resolution == AIMatchOutcome.RESOLUTION_MANUAL_BOUND
    assert outcome.final_product_id == product.id  # == candidate → correct for the report


# ── finalization on send ────────────────────────────────────────────────────


def test_finalize_on_send_snapshots_pending_rows(scene, settings, monkeypatch):
    quote, product = _draft_with_candidate(scene, settings, monkeypatch, 0.95)
    finalize_outcomes_on_send(quote)
    outcome = AIMatchOutcome.objects.get()
    assert outcome.resolution == AIMatchOutcome.RESOLUTION_SENT
    assert outcome.final_product_id == product.id
    assert outcome.resolved_at is not None


def test_finalize_on_send_deleted_line_becomes_cleared(scene, settings, monkeypatch):
    quote, _product = _draft_with_candidate(scene, settings, monkeypatch, 0.95)
    quote.items.get(imported_raw_name="Тормозная колодка").delete()
    finalize_outcomes_on_send(quote)
    outcome = AIMatchOutcome.objects.get()
    assert outcome.quote_item_id is None
    assert outcome.resolution == AIMatchOutcome.RESOLUTION_CLEARED
    assert outcome.final_product_id is None


def test_finalize_keeps_explicit_verdict_but_resnapshots_truth(scene, settings, monkeypatch):
    """A reassign verdict survives send; final_product is re-snapshotted from the sent line."""
    quote, _product = _draft_with_candidate(scene, settings, monkeypatch, 0.95)
    other = _published_product(scene, name="Колодка другая")
    item = quote.items.get(imported_raw_name="Тормозная колодка")
    reassign_quote_item_product(item.id, scene["seller_user"], other.id)
    finalize_outcomes_on_send(quote)
    outcome = AIMatchOutcome.objects.get()
    assert outcome.resolution == AIMatchOutcome.RESOLUTION_REASSIGNED
    assert outcome.final_product_id == other.id


# ── report command ──────────────────────────────────────────────────────────


def test_ai_match_report_sweeps_thresholds(scene, settings, monkeypatch):
    quote, product = _draft_with_candidate(scene, settings, monkeypatch, 0.95)
    finalize_outcomes_on_send(quote)  # → SENT, correct at any threshold ≤ 0.95
    AIMatchOutcome.objects.create(  # a resolved MISS at 0.8 confidence (candidate rejected)
        quote=quote,
        seller_company=scene["seller"],
        line_raw="Гайка М12",
        candidate_product=product,
        confidence=Decimal("0.800"),
        threshold_used=Decimal("0.900"),
        auto_bound=False,
        resolution=AIMatchOutcome.RESOLUTION_CLEARED,
        final_product=None,
    )
    out = StringIO()
    call_command("ai_match_report", stdout=out)
    text = out.getvalue()
    assert "Resolved outcomes: 2" in text
    assert "1/2" in text  # top candidate correct overall
    # At 0.7 both rows would bind → precision 50%; at 0.9 only the correct one → 100%.
    assert "0.70 |          2 |     50.0%" in text
    assert "0.90 |          1 |    100.0%" in text


def test_ai_match_report_excludes_pending_and_scopes_company(scene, settings, monkeypatch):
    _quote, _product = _draft_with_candidate(scene, settings, monkeypatch, 0.95)  # stays PENDING
    out = StringIO()
    call_command("ai_match_report", "--company", str(scene["seller"].id), stdout=out)
    assert "Resolved outcomes: 0 (pending, excluded: 1)" in out.getvalue()


def test_ai_match_report_rejects_bad_thresholds(db):
    with pytest.raises(CommandError):
        call_command("ai_match_report", "--thresholds", "abc")
    with pytest.raises(CommandError):
        call_command("ai_match_report", "--thresholds", "1.5")


# ── ACCESS-CATALOG-SCOPE: сотрудник с ограничением каталога не привязывает чужие карточки ──


@pytest.fixture
def limited(scene):
    role = scene["role"]
    role.permissions = [*role.permissions, "catalog.own_only"]
    role.save()
    return scene["seller_user"]


def _own_card(user, name):
    from core import provenance

    pub = ProductStatus.objects.get_or_create(code="PUBLISHED", defaults={"name": "Published", "sort_order": 10})[0]
    product = Product(name=name, status=pub)
    provenance.create_prepared(product, origin=provenance.Origin.manual(), author=provenance.Author.employee(user))
    return product


def test_reassigning_a_line_to_a_foreign_card_is_refused_for_a_limited_user(scene, limited, settings, monkeypatch):
    """`crm/services/quotes/bulk.py`: смена карточки в строке КП идёт через область каталога."""
    quote, _ = _draft_with_candidate(scene, settings, monkeypatch, 0.95)
    item = quote.items.get(imported_raw_name="Тормозная колодка")
    foreign = _published_product(scene, name="Чужая карточка")
    _, err = reassign_quote_item_product(item.id, limited, foreign.id)
    assert err == "PRODUCT_NOT_FOUND"
    mine = _own_card(limited, "Моя карточка")
    _, err = reassign_quote_item_product(item.id, limited, mine.id)
    assert err is None


def test_exact_binding_of_request_lines_skips_foreign_cards_for_a_limited_user(scene, limited):
    """`crm/services/draft_quote.py`: точное совпадение по ГОСТ и артикулу ищется только в области сотрудника."""
    from crm.services.draft_quote import _resolve_exact_catalog_matches

    foreign = _published_product(scene, name="Чужая по ГОСТ")
    foreign.gost_drawing = "ГОСТ-1"
    foreign.save()
    line = QuoteItem.objects.create(
        quote=scene["request_quote"], quantity=1, imported_raw_name="x", gost_drawing="ГОСТ-1"
    )
    assert _resolve_exact_catalog_matches([line]) == {line.pk: foreign.pk}
    assert _resolve_exact_catalog_matches([line], limited) == {}


def test_a_manual_invoice_line_cannot_name_a_foreign_card_for_a_limited_user(scene, limited):
    """`crm/services/manual_invoice.py`: именованная карточка строки счёта — из области сотрудника."""
    from crm.services.manual_invoice import _resolve_cards

    foreign = _published_product(scene, name="Чужая для счёта")
    mine = _own_card(limited, "Моя для счёта")
    assert _resolve_cards([("d", 1, 1, foreign.pk)], scene["deal"], limited)[1] == "INVOICE_LINE_PRODUCT_INVALID"
    cards, err = _resolve_cards([("d", 1, 1, mine.pk)], scene["deal"], limited)
    assert err is None
    assert _resolve_cards([("d", 1, 1, foreign.pk)], scene["deal"])[1] is None


# ── входы: защита проверяется на уровне, который вызывает человек ──────────────────────────


def _foreign_card_with_gost(scene, gost="ГОСТ-77"):
    card = _published_product(scene, name="Чужая по ГОСТ входа")
    card.gost_drawing = gost
    card.save()
    scene["request_quote"].items.update(gost_drawing=gost)
    return card


def test_prepare_quote_from_request_does_not_bind_a_foreign_card_for_a_limited_user(scene, limited):
    from crm.services.draft_quote import prepare_quote_from_request

    card = _foreign_card_with_gost(scene)
    quote, err, _ = prepare_quote_from_request(scene["deal"].id, limited)
    assert err is None
    assert not quote.items.filter(product=card).exists()


def test_prepare_quote_from_request_binds_it_for_a_user_without_the_limit(scene):
    from crm.services.draft_quote import prepare_quote_from_request

    card = _foreign_card_with_gost(scene)
    quote, err, _ = prepare_quote_from_request(scene["deal"].id, scene["seller_user"])
    assert err is None
    assert quote.items.filter(product=card).exists()


def test_generate_draft_quote_ai_candidates_come_from_the_limited_users_scope(scene, limited, settings, monkeypatch):
    from ai.services.matching import shortlist_products

    foreign = _published_product(scene, name="Тормозная колодка чужая")
    settings.AI_IMPORT_ENABLED = True
    settings.AI_DRAFT_MATCH_CONFIDENCE = 0.9

    def fake(lines, domain_code=None, top_k=3, user=None):
        found = shortlist_products(lines[0], domain_code, user=user)
        candidates = [{"product_id": p.id, "name": p.name, "sku": "", "confidence": 0.99, "reason": "x"} for p in found]
        return [{"line_index": 0, "name_canonical": "", "candidates": candidates}] if candidates else []

    monkeypatch.setattr("ai.services.matching.match_lines_to_catalog", fake)
    quote, err, _ = generate_draft_quote(scene["deal"].id, limited)
    assert err is None
    assert not quote.items.filter(product=foreign).exists()


def test_create_manual_invoice_refuses_a_foreign_card_for_a_limited_user(scene, limited):
    from crm.services.manual_invoice import create_manual_invoice

    foreign = _published_product(scene, name="Чужая в счёте")
    lines = [{"description": "x", "product_id": foreign.pk, "quantity": "1", "unit_price_excl_vat": "5"}]
    invoice, err = create_manual_invoice(scene["deal"].id, limited, lines=lines)
    assert invoice is None and err == "INVOICE_LINE_PRODUCT_INVALID"


def _api(user):
    from rest_framework.test import APIClient
    from rest_framework_simplejwt.tokens import RefreshToken

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def test_creating_a_quote_by_hand_prefills_without_foreign_cards_for_a_limited_user(scene, limited):
    card = _foreign_card_with_gost(scene, "ГОСТ-78")
    created = _api(limited).post("/api/v1/crm/quotes/", {"deal": scene["deal"].pk}, format="json")
    assert created.status_code == 201, created.content
    quote = Quote.objects.get(pk=created.json()["id"])
    assert quote.items.exists()
    assert not quote.items.filter(product=card).exists()


def test_quote_items_refuse_a_foreign_card_and_offer_on_post_and_patch_for_a_limited_user(scene, limited):
    foreign = _published_product(scene, name="Чужая в строке", priced=True)
    mine = _own_card(limited, "Своя в строке")
    quote = Quote.objects.create(
        deal=scene["deal"], version=5, status=scene["draft"], prepared_by=limited, seller_company=scene["seller"]
    )
    client = _api(limited)
    posted = client.post(
        "/api/v1/crm/quote-items/", {"quote": quote.pk, "quantity": 1, "product": foreign.pk}, format="json"
    )
    assert posted.status_code == 400, posted.content
    item = QuoteItem.objects.create(quote=quote, quantity=1, imported_raw_name="x")
    url = f"/api/v1/crm/quote-items/{item.pk}/"
    assert client.patch(url, {"product": foreign.pk}, format="json").status_code == 400
    offer = foreign.offers.first()
    assert client.patch(url, {"offer": offer.pk}, format="json").status_code == 400
    ok = client.patch(url, {"product": mine.pk}, format="json")
    assert ok.status_code == 200, ok.content


def test_generate_draft_quote_exact_binding_skips_a_foreign_card_for_a_limited_user(
    scene, limited, settings, monkeypatch
):
    card = _foreign_card_with_gost(scene, "ГОСТ-79")
    settings.AI_IMPORT_ENABLED = True
    monkeypatch.setattr("ai.services.matching.match_lines_to_catalog", lambda *a, **k: [])
    quote, err, _ = generate_draft_quote(scene["deal"].id, limited)
    assert err is None
    assert not quote.items.filter(product=card).exists()
