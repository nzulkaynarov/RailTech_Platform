"""CONTRACT-SHEET-1: the contract sheet prints the facts the system knows and a clean blank for the ones it does not."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone
from parties.models import Contact
from rest_framework.test import APIClient
from sales.models import QuoteItem

from accounts.models import CompanyDocumentProfile, CompanySettings
from catalog.models import Product
from core.models import DeliveryBasis, UnitOfMeasure
from core.seeds.documents import CONTRACT_BODY
from crm.models import ActivityLog, Contract
from crm.services import document_blocks
from crm.services.contract_flow import TRANSITIONS
from crm.services.signing_outbound import fingerprint
from crm.tests.test_contract_rt_docs import _render
from crm.tests.test_sign_draft_mark import _contract, _FakeHTML, world  # noqa: F401

PAYMENT = "50 % предоплата, 50 % по факту поставки"


@pytest.fixture(autouse=True)
def _rt_docs(settings):
    settings.RT_DOCS_DOCUMENTS = ("contract",)


@pytest.fixture
def sheet(world):  # noqa: F811
    CompanyDocumentProfile.objects.update_or_create(
        company=world["seller"],
        defaults={
            "legal_name": "Seller LLC",
            "legal_address": "г. Ташкент, ул. Демонстрационная, 1",
            "signatory_name": "Петров П. П.",
            "signatory_position": "Директор",
        },
    )
    buyer = world["buyer"]
    buyer.legal_address = "г. Самарканд, ул. Образцовая, 5"
    buyer.save(update_fields=["legal_address"])
    quote = world["quote"]
    quote.delivery_basis, _ = DeliveryBasis.objects.get_or_create(code="DDP", defaults={"name": "Поставка"})
    quote.payment_terms = PAYMENT
    quote.save(update_fields=["delivery_basis", "payment_terms"])
    return world


def _able(world, name: str, position: str = "") -> Contact:  # noqa: F811
    return Contact.objects.create(company=world["buyer"], name=name, position=position, can_act=True)


def _parties(seen: dict) -> list[dict]:
    block = seen["kwargs"]["blocks"]["doc.requisites_and_signatures"]
    return next(node for node in block if node["type"] == "signature")["attrs"]["parties"]


def _html(contract: Contract) -> str:
    from crm.services.contracts import _render_contract_pdf

    with patch("weasyprint.HTML", _FakeHTML):
        _render_contract_pdf(contract)
    return _FakeHTML.last


def _django_path(settings, *, templated: bool, contract: Contract) -> str:
    settings.RT_DOCS_DOCUMENTS = ()
    if templated:
        contract.frozen_template_body = CONTRACT_BODY
        contract.save(update_fields=["frozen_template_body"])
        return _html(contract)
    with patch.object(document_blocks, "company_template_for", return_value=None):
        return _html(contract)


# ── 1. signature lines ──


@pytest.mark.django_db
def test_signature_lines_name_both_sides(sheet):
    _able(sheet, "Сидоров С. С.", "Генеральный директор")
    ours, theirs = _parties(_render(_contract(sheet, "PENDING_CLIENT")))
    assert (ours["position"], ours["name"]) == ("Директор", "Петров П. П.")
    assert (theirs["position"], theirs["name"]) == ("Генеральный директор", "Сидоров С. С.")


@pytest.mark.django_db
def test_client_line_stays_blank_when_two_people_may_act(sheet):
    _able(sheet, "Сидоров С. С.")
    _able(sheet, "Алиев А. А.")
    Contact.objects.create(company=sheet["buyer"], name="Без права", can_act=False, is_primary=True)
    theirs = _parties(_render(_contract(sheet, "PENDING_CLIENT")))[1]
    assert set(theirs) == {"role"}


@pytest.mark.django_db
def test_client_line_takes_the_deals_contact_among_those_who_may_act(sheet):
    _able(sheet, "Сидоров С. С.")
    chosen = _able(sheet, "Алиев А. А.", "Директор по закупкам")
    sheet["deal"].contact = chosen
    sheet["deal"].save(update_fields=["contact"])
    assert _parties(_render(_contract(sheet, "PENDING_CLIENT")))[1]["name"] == "Алиев А. А."


@pytest.mark.django_db
def test_client_line_names_who_accepted_in_the_cabinet(sheet):
    _able(sheet, "Сидоров С. С.")
    accepted = _able(sheet, "Алиев А. А.")
    contract = _contract(sheet, "PENDING_CLIENT", client_signed_at=timezone.now())
    ActivityLog.objects.create(
        action="agreed",
        entity_type="contract",
        entity_id=contract.id,
        event_code=TRANSITIONS["client_agreed"].event_code,
        contact=accepted,
        deal=sheet["deal"],
    )
    assert _parties(_render(contract))[1]["name"] == "Алиев А. А."


@pytest.mark.django_db
def test_our_line_takes_the_stamped_signatory_over_the_company_default(sheet):
    contract = _contract(sheet, "PENDING_CLIENT", signatory_name="Иванов И. И.", signatory_position="Зам. директора")
    ours = _parties(_render(contract))[0]
    assert (ours["position"], ours["name"]) == ("Зам. директора", "Иванов И. И.")


@pytest.mark.django_db
@pytest.mark.parametrize("templated", [True, False])
def test_django_sheets_name_both_sides(sheet, settings, templated):
    _able(sheet, "Сидоров С. С.", "Генеральный директор")
    html = _django_path(settings, templated=templated, contract=_contract(sheet, "PENDING_CLIENT"))
    for expected in ("Подпись / дата · Петров П. П.", "Подпись / дата · Сидоров С. С.", "Генеральный директор"):
        assert expected in html, expected


# ── 2. delivery basis with the named place ──


@pytest.mark.django_db
def test_destination_basis_names_the_buyers_city(sheet):
    assert "на условиях поставки DDP Самарканд, Incoterms 2020" in _render(_contract(sheet, "PENDING_CLIENT"))["text"]


@pytest.mark.django_db
def test_unknown_place_is_a_blank_line(sheet):
    sheet["buyer"].legal_address = "ул. Образцовая, 5"
    sheet["buyer"].save(update_fields=["legal_address"])
    assert "DDP __________, Incoterms 2020" in _render(_contract(sheet, "PENDING_CLIENT"))["text"]


@pytest.mark.django_db
def test_origin_basis_does_not_borrow_the_buyers_city(sheet):
    sheet["quote"].delivery_basis, _ = DeliveryBasis.objects.get_or_create(code="EXW", defaults={"name": "EXW"})
    sheet["quote"].save(update_fields=["delivery_basis"])
    assert "EXW __________, Incoterms 2020" in _render(_contract(sheet, "PENDING_CLIENT"))["text"]


# ── 3. city and date once ──


@pytest.mark.django_db
def test_sheet_header_carries_city_and_date_and_the_dateline_is_not_repeated(sheet):
    seen = _render(_contract(sheet, "PENDING_CLIENT"))
    assert ("Место", "Ташкент") in [(row.label, row.value) for row in seen["kwargs"]["meta"].info]
    today = timezone.localdate().strftime("%d.%m.%Y")
    assert f"{today} г." not in seen["text"]


def test_dateline_with_other_words_is_kept():
    body = "<p>{{doc.place}}<span>{{doc.date}} г.</span></p><p>Договор от {{doc.date}} заключён.</p>"
    assert document_blocks.without_dateline(body) == "<p>Договор от {{doc.date}} заключён.</p>"


@pytest.mark.django_db
def test_templated_sheet_prints_the_date_once(sheet, settings):
    html = _django_path(settings, templated=True, contract=_contract(sheet, "PENDING_CLIENT"))
    assert html.count(timezone.localdate().strftime("%d.%m.%Y")) == 1


@pytest.mark.django_db
def test_code_sheet_prints_the_date_once_and_the_sellers_own_city(sheet, settings):
    CompanyDocumentProfile.objects.filter(company=sheet["seller"]).update(legal_address="г. Бухара, ул. Учебная, 2")
    html = _django_path(settings, templated=False, contract=_contract(sheet, "PENDING_CLIENT"))
    assert html.count(timezone.localdate().strftime("%d.%m.%Y")) == 1
    assert "г. Бухара" in html and "г. Ташкент" not in html


# ── 4. units ──


def _lines(sheet, *, all_known: bool) -> None:
    uom, _ = UnitOfMeasure.objects.get_or_create(code="H87", defaults={"name": "шт."})
    product = Product.objects.create(name="Подшипник учебный", uom=uom)
    QuoteItem.objects.create(quote=sheet["quote"], product=product, quantity=2, frozen_base_price=Decimal("1"))
    QuoteItem.objects.create(
        quote=sheet["quote"],
        imported_raw_name="Кабель",
        unit="м" if all_known else "",
        quantity=5,
        frozen_base_price=Decimal("1"),
    )


def _spec_cells(seen: dict) -> str:
    return str(seen["kwargs"]["blocks"]["doc.spec_table"])


@pytest.mark.django_db
def test_unit_comes_from_the_catalogue_card_and_per_unit_note_is_under_every_price(sheet):
    _lines(sheet, all_known=True)
    cells = _spec_cells(_render(_contract(sheet, "PENDING_CLIENT")))
    assert "2 шт." in cells and "5 м" in cells
    assert "/ 1 шт." in cells and "/ 1 м" in cells


@pytest.mark.django_db
def test_per_unit_note_is_under_no_price_when_a_line_has_no_unit(sheet):
    _lines(sheet, all_known=False)
    cells = _spec_cells(_render(_contract(sheet, "PENDING_CLIENT")))
    assert "2 шт." in cells and "/ 1" not in cells


@pytest.mark.django_db
def test_django_sheet_takes_the_catalogue_unit(sheet, settings):
    _lines(sheet, all_known=False)
    html = _django_path(settings, templated=True, contract=_contract(sheet, "PENDING_CLIENT"))
    assert "2\xa0шт." in html


# ── 5. payment terms of the accepted quote ──


@pytest.mark.django_db
def test_specification_annex_states_the_payment_terms(sheet):
    assert f"Условия оплаты: {PAYMENT}" in _render(_contract(sheet, "PENDING_CLIENT"))["text"]


@pytest.mark.django_db
@pytest.mark.parametrize("templated", [True, False])
def test_django_sheets_state_the_payment_terms(sheet, settings, templated):
    html = _django_path(settings, templated=templated, contract=_contract(sheet, "PENDING_CLIENT"))
    assert f"Условия оплаты: {PAYMENT}" in html


@pytest.mark.django_db
def test_company_default_terms_are_used_as_on_the_quote_sheet(sheet):
    sheet["quote"].payment_terms = ""
    sheet["quote"].save(update_fields=["payment_terms"])
    CompanySettings.objects.update_or_create(company=sheet["seller"], defaults={"default_payment_terms": "Постоплата"})
    assert "Условия оплаты: Постоплата" in _render(_contract(sheet, "PENDING_CLIENT"))["text"]


@pytest.mark.django_db
def test_template_with_its_own_payment_placeholder_gets_no_second_line(sheet):
    body = CONTRACT_BODY.replace("<h2>3.", "<p>Оплата: {{doc.payment_terms}}.</p><h2>3.")
    seen = _render(_contract(sheet, "PENDING_CLIENT", frozen_template_body=body))
    assert f"Оплата: {PAYMENT}." in seen["text"]
    assert "Условия оплаты:" not in seen["text"]


@pytest.mark.django_db
def test_unknown_payment_terms_are_a_blank_in_the_placeholder(sheet):
    sheet["quote"].payment_terms = ""
    sheet["quote"].save(update_fields=["payment_terms"])
    body = CONTRACT_BODY.replace("<h2>3.", "<p>Оплата: {{doc.payment_terms}}.</p><h2>3.")
    seen = _render(_contract(sheet, "PENDING_CLIENT", frozen_template_body=body))
    assert "Оплата: __________." in seen["text"]


@pytest.mark.django_db
def test_unknown_payment_terms_add_no_line(sheet):
    sheet["quote"].payment_terms = ""
    sheet["quote"].save(update_fields=["payment_terms"])
    assert "Условия оплаты" not in _render(_contract(sheet, "PENDING_CLIENT"))["text"]


# ── an issued contract keeps its file ──


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["PENDING_CLIENT", "SIGNED"])
def test_issued_contract_keeps_its_stored_file_and_edition(sheet, status):
    from crm.models import ContractStatus

    ContractStatus.objects.get_or_create(code=status, defaults={"name": status, "sort_order": 10})
    contract = _contract(sheet, status)
    contract.pdf_file.save("Contract_issued.pdf", ContentFile(b"%PDF-1.7 issued"))
    contract.refresh_from_db()
    edition = fingerprint("contract", contract)
    sheet["user"].is_superuser = True
    sheet["user"].save(update_fields=["is_superuser"])
    client = APIClient()
    client.force_authenticate(sheet["user"])
    with patch("crm.tasks.render_document_pdf.delay") as render:
        response = client.get(f"/api/v1/crm/contracts/{contract.pk}/download-pdf/")
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"%PDF-1.7 issued"
    render.assert_not_called()
    contract.refresh_from_db()
    assert fingerprint("contract", contract) == edition
