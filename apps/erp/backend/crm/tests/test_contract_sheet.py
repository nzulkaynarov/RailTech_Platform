"""CONTRACT-SHEET-1: the contract sheet prints the facts the system knows and a clean blank for the ones it does not."""

import hashlib
import json
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from parties.models import Contact
from rest_framework.test import APIClient
from sales.models import QuoteItem

from accounts.models import CompanyDocumentProfile, CompanySettings
from catalog.models import Product
from core.models import DeliveryBasis, UnitOfMeasure
from core.seeds.documents import CONTRACT_BODY
from crm.models import ActivityLog, Contract, ContractStatus
from crm.services import document_blocks
from crm.services.contract_flow import TRANSITIONS
from crm.services.documents.contract_frame import supply_frame
from crm.services.documents.contract_sheet import freeze_sheet
from crm.services.documents.contract_signers import accepted_by
from crm.services.documents.projection import line_units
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


def _issued(world, status: str = "PENDING_CLIENT", **extra) -> Contract:  # noqa: F811
    """A contract that went out: with the facts of its sheet frozen."""
    contract = _contract(world, status, **extra)
    freeze_sheet(contract)
    return contract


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
    ours, theirs = _parties(_render(_issued(sheet, "PENDING_CLIENT")))
    assert (ours["position"], ours["name"]) == ("Директор", "Петров П. П.")
    assert (theirs["position"], theirs["name"]) == ("Генеральный директор", "Сидоров С. С.")


@pytest.mark.django_db
def test_client_line_stays_blank_when_two_people_may_act(sheet):
    _able(sheet, "Сидоров С. С.")
    _able(sheet, "Алиев А. А.")
    Contact.objects.create(company=sheet["buyer"], name="Без права", can_act=False, is_primary=True)
    theirs = _parties(_render(_issued(sheet, "PENDING_CLIENT")))[1]
    assert set(theirs) == {"role"}


@pytest.mark.django_db
def test_client_line_takes_the_deals_contact_among_those_who_may_act(sheet):
    _able(sheet, "Сидоров С. С.")
    chosen = _able(sheet, "Алиев А. А.", "Директор по закупкам")
    sheet["deal"].contact = chosen
    sheet["deal"].save(update_fields=["contact"])
    assert _parties(_render(_issued(sheet, "PENDING_CLIENT")))[1]["name"] == "Алиев А. А."


@pytest.mark.django_db
def test_client_line_names_who_accepted_in_the_cabinet(sheet):
    _able(sheet, "Сидоров С. С.")
    accepted = _able(sheet, "Алиев А. А.")
    contract = _issued(sheet, "PENDING_CLIENT", client_signed_at=timezone.now())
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
    contract = _issued(sheet, "PENDING_CLIENT", signatory_name="Иванов И. И.", signatory_position="Зам. директора")
    ours = _parties(_render(contract))[0]
    assert (ours["position"], ours["name"]) == ("Зам. директора", "Иванов И. И.")


@pytest.mark.django_db
@pytest.mark.parametrize("templated", [True, False])
def test_django_sheets_name_both_sides(sheet, settings, templated):
    _able(sheet, "Сидоров С. С.", "Генеральный директор")
    html = _django_path(settings, templated=templated, contract=_issued(sheet, "PENDING_CLIENT"))
    for expected in ("Подпись / дата · Петров П. П.", "Подпись / дата · Сидоров С. С.", "Генеральный директор"):
        assert expected in html, expected


# ── 2. delivery basis with the named place ──


@pytest.mark.django_db
def test_destination_basis_names_the_buyers_city(sheet):
    assert "на условиях поставки DDP Самарканд, Incoterms 2020" in _render(_issued(sheet, "PENDING_CLIENT"))["text"]


@pytest.mark.django_db
def test_unknown_place_is_a_blank_line(sheet):
    sheet["buyer"].legal_address = "ул. Образцовая, 5"
    sheet["buyer"].save(update_fields=["legal_address"])
    assert "DDP __________, Incoterms 2020" in _render(_issued(sheet, "PENDING_CLIENT"))["text"]


@pytest.mark.django_db
def test_origin_basis_does_not_borrow_the_buyers_city(sheet):
    sheet["quote"].delivery_basis, _ = DeliveryBasis.objects.get_or_create(code="EXW", defaults={"name": "EXW"})
    sheet["quote"].save(update_fields=["delivery_basis"])
    assert "EXW __________, Incoterms 2020" in _render(_issued(sheet, "PENDING_CLIENT"))["text"]


# ── 3. city and date once ──


@pytest.mark.django_db
def test_sheet_header_carries_city_and_date_and_the_dateline_is_not_repeated(sheet):
    seen = _render(_issued(sheet, "PENDING_CLIENT"))
    assert ("Место", "Ташкент") in [(row.label, row.value) for row in seen["kwargs"]["meta"].info]
    today = timezone.localdate().strftime("%d.%m.%Y")
    assert f"{today} г." not in seen["text"]


def test_dateline_with_other_words_is_kept():
    body = "<p>{{doc.place}}<span>{{doc.date}} г.</span></p><p>Договор от {{doc.date}} заключён.</p>"
    assert document_blocks.without_dateline(body) == "<p>Договор от {{doc.date}} заключён.</p>"


@pytest.mark.django_db
def test_templated_sheet_prints_the_date_once(sheet, settings):
    html = _django_path(settings, templated=True, contract=_issued(sheet, "PENDING_CLIENT"))
    assert html.count(timezone.localdate().strftime("%d.%m.%Y")) == 1


@pytest.mark.django_db
def test_code_sheet_prints_the_date_once_and_the_sellers_own_city(sheet, settings):
    CompanyDocumentProfile.objects.filter(company=sheet["seller"]).update(legal_address="г. Бухара, ул. Учебная, 2")
    html = _django_path(settings, templated=False, contract=_issued(sheet, "PENDING_CLIENT"))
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
    cells = _spec_cells(_render(_issued(sheet, "PENDING_CLIENT")))
    assert "2 шт." in cells and "5 м" in cells
    assert "/ 1 шт." in cells and "/ 1 м" in cells


@pytest.mark.django_db
def test_per_unit_note_is_under_no_price_when_a_line_has_no_unit(sheet):
    _lines(sheet, all_known=False)
    cells = _spec_cells(_render(_issued(sheet, "PENDING_CLIENT")))
    assert "2 шт." in cells and "/ 1" not in cells


@pytest.mark.django_db
def test_django_sheet_takes_the_catalogue_unit(sheet, settings):
    _lines(sheet, all_known=False)
    html = _django_path(settings, templated=True, contract=_issued(sheet, "PENDING_CLIENT"))
    assert "2\xa0шт." in html


# ── 5. payment terms of the accepted quote ──


@pytest.mark.django_db
def test_specification_annex_states_the_payment_terms(sheet):
    assert f"Условия оплаты: {PAYMENT}" in _render(_issued(sheet, "PENDING_CLIENT"))["text"]


@pytest.mark.django_db
@pytest.mark.parametrize("templated", [True, False])
def test_django_sheets_state_the_payment_terms(sheet, settings, templated):
    html = _django_path(settings, templated=templated, contract=_issued(sheet, "PENDING_CLIENT"))
    assert f"Условия оплаты: {PAYMENT}" in html


@pytest.mark.django_db
def test_company_default_terms_are_used_as_on_the_quote_sheet(sheet):
    sheet["quote"].payment_terms = ""
    sheet["quote"].save(update_fields=["payment_terms"])
    CompanySettings.objects.update_or_create(company=sheet["seller"], defaults={"default_payment_terms": "Постоплата"})
    assert "Условия оплаты: Постоплата" in _render(_issued(sheet, "PENDING_CLIENT"))["text"]


@pytest.mark.django_db
def test_template_with_its_own_payment_placeholder_gets_no_second_line(sheet):
    body = CONTRACT_BODY.replace("<h2>3.", "<p>Оплата: {{doc.payment_terms}}.</p><h2>3.")
    seen = _render(_issued(sheet, "PENDING_CLIENT", frozen_template_body=body))
    assert f"Оплата: {PAYMENT}." in seen["text"]
    assert "Условия оплаты:" not in seen["text"]


@pytest.mark.django_db
def test_unknown_payment_terms_are_a_blank_in_the_placeholder(sheet):
    sheet["quote"].payment_terms = ""
    sheet["quote"].save(update_fields=["payment_terms"])
    body = CONTRACT_BODY.replace("<h2>3.", "<p>Оплата: {{doc.payment_terms}}.</p><h2>3.")
    seen = _render(_issued(sheet, "PENDING_CLIENT", frozen_template_body=body))
    assert "Оплата: __________." in seen["text"]


@pytest.mark.django_db
def test_unknown_payment_terms_add_no_line(sheet):
    sheet["quote"].payment_terms = ""
    sheet["quote"].save(update_fields=["payment_terms"])
    assert "Условия оплаты" not in _render(_issued(sheet, "PENDING_CLIENT"))["text"]


# ── an issued contract keeps its file ──


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["PENDING_CLIENT", "SIGNED"])
def test_issued_contract_keeps_its_stored_file_and_edition(sheet, status):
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


# ── 6. the facts are frozen when the contract goes out ──

OLD_DATELINE = "<p>г. Ташкент<span>{{doc.date}} г.</span></p>"
STAMP = {
    "decision": "signed",
    "signer": {"crm_user_id": 3, "full_name": "Рустам Директоров", "position": "Генеральный директор"},
    "basis": "charter",
    "basis_text": "на основании Устава",
    "verification_code": "SHEET00001",
    "signed_at": "2026-11-07T03:00:00Z",
}


def _sheet_texts(contract: Contract) -> Counter:
    """Everything the file prints, letterhead and info block included."""
    from crm.tests.test_contract_rt_docs import _texts

    seen = _render(contract)
    nodes = [seen["body"]["doc"], *[n for block in seen["kwargs"]["blocks"].values() for n in block]]
    printed = [t for node in nodes for t in _texts(node)]
    letterhead, meta = seen["kwargs"]["letterhead"], seen["kwargs"]["meta"]
    printed += [letterhead.company_name, *letterhead.requisites, *letterhead.footer]
    printed += [line for column in letterhead.footer_columns for line in (column.title, *column.lines) if line]
    printed += [f"{row.label}: {row.value}" for row in meta.info]
    signature = seen["kwargs"]["blocks"]["doc.requisites_and_signatures"]
    printed += [str(party) for node in signature if node["type"] == "signature" for party in node["attrs"]["parties"]]
    return Counter(printed)


def _everything_changes(world) -> Contact:  # noqa: F811
    """Each live record the sheet reads is edited; returns the contact who now has the right to act."""
    CompanySettings.objects.update_or_create(
        company=world["seller"], defaults={"default_payment_terms": "Другие условия оплаты"}
    )
    CompanyDocumentProfile.objects.filter(company=world["seller"]).update(
        legal_name="Renamed LLC",
        legal_address="г. Бухара, ул. Новая, 9",
        signatory_name="Новиков Н. Н.",
        signatory_position="И. о. директора",
    )
    seller = world["seller"]
    seller.legal_address = "г. Бухара, ул. Новая, 9"
    seller.save(update_fields=["legal_address"])
    buyer = world["buyer"]
    buyer.name, buyer.legal_address = "Buyer Renamed", "г. Навои, ул. Другая, 3"
    buyer.save(update_fields=["name", "legal_address"])
    Contact.objects.filter(company=buyer).update(can_act=False)
    Product.objects.update(name="Переименованный товар")
    UnitOfMeasure.objects.filter(code="H87").update(name="компл.")
    return _able(world, "Новый Н. Н.", "Начальник отдела")


@pytest.fixture
def issued(sheet):
    """A contract that went out with the company's default payment terms and one person entitled to act."""
    ContractStatus.objects.get_or_create(code="PENDING_MANAGER", defaults={"name": "agreed", "sort_order": 20})
    sheet["quote"].payment_terms = ""
    sheet["quote"].save(update_fields=["payment_terms"])
    CompanySettings.objects.update_or_create(company=sheet["seller"], defaults={"default_payment_terms": PAYMENT})
    _lines(sheet, all_known=True)
    sheet["contact"] = _able(sheet, "Сидоров С. С.", "Генеральный директор")
    return sheet


def _accept(contract: Contract, contact: Contact, capture) -> int:
    """The client accepts in the Cabinet; returns how many times the file was queued for a new render."""
    from crm.services.contracts import sign_contract_by_client

    with patch("crm.tasks.render_document_pdf.delay") as render, capture(execute=True):
        _, error = sign_contract_by_client(contract.pk, portal_contact=contact)
    assert error is None, error
    contract.refresh_from_db()
    return render.call_count


@pytest.mark.django_db
def test_acceptance_after_every_fact_changed_adds_only_who_accepted(issued, django_capture_on_commit_callbacks):
    contract = _issued(issued)
    before = _sheet_texts(contract)
    successor = _everything_changes(issued)
    assert _accept(contract, successor, django_capture_on_commit_callbacks) == 1
    after = _sheet_texts(contract)
    assert before - after == Counter()
    assert after - before == Counter({"Согласовано в кабинете: Новый Н. Н.": 1})


@pytest.mark.django_db
def test_acceptance_by_the_printed_signatory_does_not_touch_the_file(issued, django_capture_on_commit_callbacks):
    contract = _issued(issued)
    _render(contract)
    assert _accept(contract, issued["contact"], django_capture_on_commit_callbacks) == 0


@pytest.mark.django_db
def test_our_signature_after_acceptance_adds_only_the_stamp(issued, django_capture_on_commit_callbacks):
    from integration.models import CommercialSigningRequest as Request
    from integration.services.eds_inbound import apply_signing_decided

    contract = _issued(issued)
    before = _sheet_texts(contract)
    _everything_changes(issued)
    Contact.objects.filter(pk=issued["contact"].pk).update(can_act=True)
    _accept(contract, Contact.objects.get(pk=issued["contact"].pk), django_capture_on_commit_callbacks)
    Request.objects.create(
        kind="contract", object_id=contract.pk, number=contract.number, fingerprint=fingerprint("contract", contract)
    )
    outcome = apply_signing_decided(
        {**STAMP, "object": {"kind": "contract", "object_id": contract.pk, "number": contract.number}}
    )
    assert (outcome.applied, outcome.reason) == (True, "contract_signed")
    contract.refresh_from_db()
    after = _sheet_texts(contract)
    assert before - after == Counter()
    added = sorted((after - before).elements())
    assert "Подписал: Рустам Директоров" in added
    assert not [t for t in added if "Новиков" in t or "Renamed" in t or "Бухара" in t or "Навои" in t], added


@pytest.mark.django_db
def test_contract_issued_before_keeps_the_previous_sheet_and_its_file(issued, django_capture_on_commit_callbacks):
    contract = _contract(issued, "PENDING_CLIENT")  # no snapshot: it went out before the sheet was frozen
    seen = _render(contract)
    assert "Условия оплаты" not in seen["text"]
    assert f"на условиях поставки DDP ({issued['quote'].delivery_basis.name})" in seen["text"]
    assert [set(party) for party in _parties(seen)] == [{"role"}, {"role"}]
    before = _sheet_texts(contract)
    contract.refresh_from_db()
    stored = contract.pdf_file.name
    assert _accept(contract, issued["contact"], django_capture_on_commit_callbacks) == 0
    assert contract.pdf_file.name == stored
    assert _sheet_texts(contract) == before


@pytest.mark.django_db
def test_fingerprint_of_a_contract_issued_before_is_unchanged(sheet):
    contract = _contract(sheet, "PENDING_CLIENT")
    content = json.dumps(
        [contract.frozen_template_body, contract.wording_selections, "", "", contract.notes], sort_keys=True
    )
    raw = f"contract|{contract.pk}|{contract.number}|112.00|UZS|{hashlib.sha256(content.encode()).hexdigest()}"
    contract.refresh_from_db()
    assert fingerprint("contract", contract) == hashlib.sha256(raw.encode()).hexdigest()
    freeze_sheet(contract)
    contract.refresh_from_db()
    assert fingerprint("contract", contract) != hashlib.sha256(raw.encode()).hexdigest()


@pytest.mark.django_db
@pytest.mark.parametrize("frozen", [True, False])
def test_comparison_with_the_clients_earlier_download_finds_no_differences(issued, frozen):
    from io import BytesIO

    from crm.services.contract_compare import compare_upload, contract_docx

    contract = _issued(issued) if frozen else _contract(issued, "PENDING_CLIENT")
    downloaded = BytesIO(contract_docx(contract))
    if frozen:
        _everything_changes(issued)
    result = compare_upload(Contract.objects.get(pk=contract.pk), downloaded, "ours.docx")
    assert result["comparable"] and result["items"] == [], result["items"]


@pytest.mark.django_db
def test_sending_freezes_and_a_new_edition_drops_the_snapshot(issued):
    from crm.services import contract_flow

    ContractStatus.objects.get_or_create(code="REJECTED", defaults={"name": "r", "sort_order": 30})
    issued["user"].is_superuser = True
    issued["user"].save(update_fields=["is_superuser"])
    contract = _contract(issued, "DRAFT")
    with (
        patch.object(contract_flow, "send_blocker", return_value=None),
        patch("crm.services.outbox.confirmed", return_value=None),
        patch.object(contract_flow, "is_staff", return_value=True),
    ):
        sent, error = contract_flow.apply_transition(contract.pk, "send_to_client", issued["user"], send_token="t")
        assert error is None, error
        assert Contract.objects.get(pk=contract.pk).sheet_snapshot["payment_terms"] == PAYMENT
        contract_flow.apply_transition(contract.pk, "reject", issued["user"], reason="нет")
        _, error = contract_flow.apply_transition(contract.pk, "revise", issued["user"])
        assert error is None, error
    assert Contract.objects.get(pk=contract.pk).sheet_snapshot is None


@pytest.mark.django_db
def test_a_draft_sent_to_signature_keeps_what_the_signer_saw(issued):
    from integration.models import CommercialSigningRequest as Request
    from integration.models import CrmUserMapping

    from crm.services.documents.contract_sheet import freeze_on_issue
    from crm.services.signing_outbound import request_commercial_signing

    CrmUserMapping.objects.get_or_create(user=issued["user"], defaults={"crm_user_id": 7001})
    contract = _contract(issued, "DRAFT")
    with patch("crm.services.signing_outbound.get_bus"):
        request_commercial_signing(kind="contract", doc=contract, user=issued["user"])
    shown = Contract.objects.get(pk=contract.pk)
    assert shown.sheet_snapshot["ours"][0] == "Петров П. П."
    _everything_changes(issued)
    freeze_on_issue(shown)  # sending while on signature, or after it
    assert Contract.objects.get(pk=contract.pk).sheet_snapshot["ours"][0] == "Петров П. П."
    assert "Петров П. П." in str(_render(shown)["kwargs"]["blocks"])
    Request.objects.filter(object_id=contract.pk).update(status=Request.Status.REJECTED)
    assert "Новиков Н. Н." in str(_render(shown)["kwargs"]["blocks"])  # refused: a draft in work again


@pytest.mark.django_db
def test_acceptance_of_the_previous_edition_is_not_printed(sheet):
    contract = _contract(sheet, "PENDING_CLIENT", client_signed_at=timezone.now())
    for code, contact in (("client_agreed", _able(sheet, "Алиев А. А.")), ("revise", None)):
        ActivityLog.objects.create(
            action=code,
            entity_type="contract",
            entity_id=contract.id,
            event_code=TRANSITIONS[code].event_code,
            contact=contact,
            deal=sheet["deal"],
        )
    assert accepted_by(contract).name == ""


@pytest.mark.django_db
def test_line_units_read_the_catalogue_once(sheet, django_assert_num_queries):
    _lines(sheet, all_known=False)
    items = list(QuoteItem.objects.filter(quote=sheet["quote"]).select_related("product").order_by("pk"))
    items += [QuoteItem(quote=sheet["quote"], unit_code="H87") for _ in range(3)]
    with django_assert_num_queries(1):
        assert line_units(items) == ["шт.", "", "шт.", "шт.", "шт."]


@pytest.mark.django_db
@pytest.mark.parametrize("templated", [True, False, None])
def test_braces_in_payment_terms_are_printed_not_filled(sheet, settings, templated):
    sheet["quote"].payment_terms = "по {{doc.total}}"
    sheet["quote"].save(update_fields=["payment_terms"])
    body = CONTRACT_BODY.replace("<h2>3.", "<p>Оплата: {{doc.payment_terms}}.</p><h2>3.")
    contract = _issued(sheet, frozen_template_body=body if templated is None else "")
    if templated is None:
        printed = _render(contract)["text"]
    else:
        printed = _django_path(settings, templated=templated, contract=contract)
    assert "по {\u200b{doc.total}\u200b}" in printed


def test_dateline_with_the_city_typed_by_hand_is_dropped_and_an_image_is_kept():
    drop = document_blocks.without_dateline
    assert drop(OLD_DATELINE, "Ташкент") == ""
    assert drop("<p>Ташкент, {{doc.date}}</p>", "Ташкент") == ""
    assert drop(OLD_DATELINE, "Бухара") == OLD_DATELINE
    stamped = '<p><img src="seal.png">{{doc.date}}</p>'
    assert drop(stamped, "Ташкент") == stamped


@pytest.mark.django_db
def test_a_template_copied_with_a_typed_city_prints_the_date_once(sheet):
    body = CONTRACT_BODY.replace("<h2>1.", OLD_DATELINE + "<h2>1.", 1)
    today = timezone.localdate().strftime("%d.%m.%Y")
    assert f"{today} г." not in _render(_issued(sheet, frozen_template_body=body))["text"]


@pytest.mark.django_db
def test_other_frames_keep_blank_lines_and_their_dateline(sheet):
    _able(sheet, "Сидоров С. С.")
    other = replace(supply_frame(), supply=False)
    today = timezone.localdate().strftime("%d.%m.%Y")
    with (
        patch("crm.services.documents.contract_frame.frame_of", return_value=other),
        patch("crm.services.documents.contract_sheet.frame_of", return_value=other),
    ):
        seen = _render(_issued(sheet, frozen_template_body=OLD_DATELINE))
    assert [set(party) for party in _parties(seen)] == [{"role"}, {"role"}]
    assert f"{today} г." in seen["text"]


@pytest.mark.django_db
def test_snapshot_migration_goes_both_ways():
    def columns() -> set:
        with connection.cursor() as cursor:
            table = connection.introspection.get_table_description(cursor, Contract._meta.db_table)
        return {column.name for column in table}

    def migrate(name: str) -> None:
        connection.cursor().execute("SET CONSTRAINTS ALL IMMEDIATE")
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate([("sales", name)])

    migrate("0039_fulfillment_announced")
    assert "sheet_snapshot" not in columns()
    migrate("0040_contract_sheet_snapshot")
    assert "sheet_snapshot" in columns()
