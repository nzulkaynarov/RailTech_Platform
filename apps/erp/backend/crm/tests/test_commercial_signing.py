"""Тесты регламентированного подписания официальных коммерческих документов ERP (SIGN-4, ADR-0024):
- отправка запроса `uz.railtech.erp.signing.requested.v1` через `crm.services.signing_outbound`;
- приём решения `uz.railtech.eds.signing.decided.v1` через `integration.services.eds_inbound`;
- фиксация реквизитов подписания и создание публичной проекции PortalDocumentVerification.
"""

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.core.files.base import ContentFile
from integration.models import CommercialSigningRequest as Request
from integration.models import CrmUserMapping
from portal.models import PortalDocumentVerification
from rest_framework.test import APIClient

from accounts.models import CompanyRole
from crm.models import Contract, ContractStatus
from crm.services.contracts import signing_pdf_key
from crm.tests.test_permission_guards import (  # noqa: F401 — фикстуры
    _make_member,
    _make_user,
    _sent_quote,
    buyer_company,
    deal,
    lookups,
    seller_company,
)

SIGNED = {
    "decision": "signed",
    "signer": {"crm_user_id": 3, "full_name": "Рустам Директоров", "position": "Генеральный директор"},
    "authority_id": "11111111-1111-1111-1111-111111111111",
    "basis": "charter",
    "basis_text": "на основании Устава",
    "verification_url": "https://cabinet.railtech.uz/v/X",
    "signed_at": "2026-11-07T03:00:00Z",
    "comment": None,
    "actor": {"type": "staff", "crm_user_id": 3},
}


def _version_of(kind, doc):
    """The edition EDS answers about: the one of the latest request (`signing_outbound.edition_of`)."""
    from crm.services.signing_outbound import edition_of

    request = Request.objects.filter(kind=kind, object_id=doc.pk).order_by("-created_at", "-id").first()
    return edition_of(kind, doc, request.fingerprint) if request else None


def _signed(kind, doc, code):
    return {
        **SIGNED,
        "object": {"kind": kind, "object_id": doc.pk, "number": doc.number, "version": _version_of(kind, doc)},
        "verification_code": code,
    }


def _pending(kind, doc, user=None):
    from crm.services.signing_outbound import fingerprint

    return Request.objects.create(
        kind=kind, object_id=doc.pk, number=doc.number, fingerprint=fingerprint(kind, doc), requested_by=user
    )


def _seller(seller_company, email):  # noqa: F811
    user = _make_user(email)
    _make_member(user, seller_company, is_primary=True)
    CrmUserMapping.objects.create(crm_user_id=user.pk + 5000, user=user)
    return user


def _contract(deal, quote):  # noqa: F811
    return Contract.objects.create(
        deal=deal,
        quote=quote,
        number="ДОГ-2026/01",
        status=ContractStatus.objects.get(code="DRAFT"),
        total_amount=Decimal("100000.00"),
    )


@pytest.mark.django_db
def test_request_publishes_event_with_the_mapped_crm_user(lookups, deal, seller_company):  # noqa: F811
    from crm.services.signing_outbound import SIGNING_REQUESTED, request_commercial_signing

    seller = _seller(seller_company, "signer_test@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))

    with patch("crm.services.signing_outbound.get_bus") as mock_get_bus:
        mock_get_bus.return_value = MagicMock()
        request_commercial_signing(kind="contract", doc=contract, user=seller)

    event_type, data = mock_get_bus.return_value.publish.call_args[0][:2]
    assert event_type == SIGNING_REQUESTED
    assert data["object"]["kind"] == "contract"
    assert data["requested_by"]["crm_user_id"] == seller.pk + 5000
    assert data["requested_signer"] is None
    assert Request.objects.get(object_id=contract.pk).status == "pending"


@pytest.mark.django_db
def test_user_without_crm_mapping_is_refused(lookups, deal, seller_company):  # noqa: F811
    from crm.services.signing_outbound import SigningRequestError, request_commercial_signing

    seller = _make_user("no_mapping@seller.test")
    _make_member(seller, seller_company, is_primary=True)
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))

    with pytest.raises(SigningRequestError) as err:
        request_commercial_signing(kind="contract", doc=contract, user=seller)
    assert err.value.code == "NO_CRM_USER"


@pytest.mark.django_db
def test_second_request_for_the_same_edition_is_refused(lookups, deal, seller_company):  # noqa: F811
    from crm.services.signing_outbound import SigningRequestError, request_commercial_signing

    seller = _seller(seller_company, "twice@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    with patch("crm.services.signing_outbound.get_bus", return_value=MagicMock()):
        request_commercial_signing(kind="contract", doc=contract, user=seller)
        with pytest.raises(SigningRequestError) as err:
            request_commercial_signing(kind="contract", doc=contract, user=seller)
    assert err.value.code == "ALREADY_REQUESTED"


@pytest.mark.django_db
def test_signed_document_cannot_be_sent_again(lookups, deal, seller_company):  # noqa: F811
    from crm.services.signing_outbound import SigningRequestError, request_commercial_signing

    seller = _seller(seller_company, "resign@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    contract.verification_code = "ABCDEF1234"
    contract.save(update_fields=["verification_code"])
    with pytest.raises(SigningRequestError) as err:
        request_commercial_signing(kind="contract", doc=contract, user=seller)
    assert err.value.code == "ALREADY_SIGNED"


@pytest.mark.django_db
@pytest.mark.parametrize(("code", "expected"), [("SIGNED", "ALREADY_SIGNED"), ("CANCELLED", "DOCUMENT_CLOSED")])
def test_signed_or_cancelled_contract_is_not_sent_for_signing(
    lookups, deal, seller_company, code, expected  # noqa: F811
):
    """Plan 0.7 (FR-30): «На подпись» on a contract signed by the parties or cancelled is refused."""
    from sales.models import ContractStatus

    from crm.services.signing_outbound import SigningRequestError, request_commercial_signing

    seller = _seller(seller_company, f"closed-{code.lower()}@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    contract.status = ContractStatus.objects.get_or_create(code=code, defaults={"name": code})[0]
    contract.save(update_fields=["status"])
    with pytest.raises(SigningRequestError) as err:
        request_commercial_signing(kind="contract", doc=contract, user=seller)
    assert err.value.code == expected


@pytest.mark.django_db
def test_signature_is_applied_and_projection_written(lookups, deal, seller_company):  # noqa: F811
    from integration.services.eds_inbound import apply_signing_decided

    seller = _seller(seller_company, "contract_signer@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    request = _pending("contract", contract, seller)

    with patch("crm.services.contracts._render_contract_pdf") as mock_pdf:
        outcome = apply_signing_decided(_signed("contract", contract, "DOG7890123"))
    assert (outcome.applied, outcome.reason) == (True, "contract_signed")
    assert mock_pdf.called

    contract.refresh_from_db()
    request.refresh_from_db()
    assert contract.verification_code == "DOG7890123"
    assert contract.manager_signed_at is not None
    assert request.status == "signed"
    assert PortalDocumentVerification.objects.get(code="DOG7890123").status == "valid"


@pytest.mark.django_db
def test_changed_document_is_not_signed(lookups, deal, seller_company):  # noqa: F811
    from integration.services.eds_inbound import apply_signing_decided

    seller = _seller(seller_company, "changed@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    request = _pending("contract", contract, seller)
    contract.total_amount = Decimal("999999.00")
    contract.save(update_fields=["total_amount", "updated_at"])

    outcome = apply_signing_decided(_signed("contract", contract, "CHANGED123"))

    assert outcome.reason == "stale"
    contract.refresh_from_db()
    request.refresh_from_db()
    assert contract.verification_code == ""
    assert request.status == "stale"
    assert not PortalDocumentVerification.objects.filter(code="CHANGED123").exists()


@pytest.mark.django_db
def test_decision_without_an_open_request_changes_nothing(lookups, deal, seller_company):  # noqa: F811
    from integration.services.eds_inbound import apply_signing_decided

    seller = _seller(seller_company, "none@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))

    outcome = apply_signing_decided(_signed("contract", contract, "NOREQUEST1"))

    assert (outcome.applied, outcome.reason) == (False, "no_pending_request")
    assert not PortalDocumentVerification.objects.filter(code="NOREQUEST1").exists()


@pytest.mark.django_db
def test_rejection_is_recorded_and_the_author_is_told(lookups, deal, seller_company):  # noqa: F811
    from integration.services.eds_inbound import apply_signing_decided

    from notifications.models import Notification

    seller = _seller(seller_company, "rejected@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    request = _pending("contract", contract, seller)

    outcome = apply_signing_decided(
        {
            "object": {
                "kind": "contract",
                "object_id": contract.pk,
                "number": contract.number,
                "version": _version_of("contract", contract),
            },
            "decision": "rejected",
            "comment": "Сумма превышает лимит",
            "actor": {"type": "system"},
        }
    )

    assert outcome.reason == "rejected"
    request.refresh_from_db()
    assert (request.status, request.comment) == ("rejected", "Сумма превышает лимит")
    assert Notification.objects.filter(user=seller, message="Сумма превышает лимит").exists()


@pytest.mark.django_db
def test_signed_draft_contract_is_no_longer_a_project(lookups, deal, seller_company):  # noqa: F811
    from crm.services.documents.draft import contract_is_draft

    seller = _seller(seller_company, "draft@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    assert contract_is_draft(contract) is True
    contract.verification_code = "ABCDEF1234"
    assert contract_is_draft(contract) is False


@pytest.mark.django_db
def test_quote_signature_keeps_the_issue_date_on_the_verification_record(lookups, deal, seller_company):  # noqa: F811
    """IQ-1: «Выпущено» на /v/<код> — день отправки КП клиенту; ни поздняя выдача записи, ни подпись его не двигают."""
    import datetime

    from django.utils import timezone
    from integration.services.eds_inbound import apply_signing_decided

    from crm.services.quotes.verification import ensure_quote_verification

    seller = _seller(seller_company, "quote_signer@seller.test")
    quote = _sent_quote(deal, prepared_by=seller)
    sent_at = timezone.now() - datetime.timedelta(days=20)
    type(quote).objects.filter(pk=quote.pk).update(frozen_at=sent_at, number="KP-2026/007")
    quote.refresh_from_db()
    issued = ensure_quote_verification(quote)  # запись заводится позже отправки (первое открытие после выкладки)
    sent_day = timezone.localtime(sent_at).date()
    assert PortalDocumentVerification.objects.get(code=issued).date == sent_day

    _pending("quote", quote, seller)
    with patch("integration.services.eds_inbound._render_signed_pdf"):
        apply_signing_decided(_signed("quote", quote, "QSIGN12345"))
    assert PortalDocumentVerification.objects.get(code="QSIGN12345").date == sent_day
    assert PortalDocumentVerification.objects.get(code=issued).date == sent_day


@pytest.mark.django_db
def test_signed_projection_date_is_the_company_day_not_utc(lookups, deal, seller_company):  # noqa: F811
    """INVOICE-DUE-LOCALDATE: signed 2026-11-05 21:30 UTC is 02:30 on the 6th in Tashkent — «Выпущено» is the 6th."""
    from integration.services.eds_inbound import apply_signing_decided

    seller = _seller(seller_company, "night_signer@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    _pending("contract", contract, seller)

    with patch("crm.services.contracts._render_contract_pdf"):
        apply_signing_decided({**_signed("contract", contract, "NIGHT12345"), "signed_at": "2026-11-05T21:30:00Z"})
    assert str(PortalDocumentVerification.objects.get(code="NIGHT12345").date) == "2026-11-06"


@pytest.mark.django_db
def test_signing_window_shows_the_numbered_contract_and_keeps_the_stored_draft(
    lookups, deal, seller_company  # noqa: F811
):
    from crm.services.contracts import render_signing_pdf
    from crm.views.billing import _stream_signing_pdf

    seller = _seller(seller_company, "window@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    _pending("contract", contract, seller)
    with patch("crm.tasks.render_document_pdf.delay") as queued:
        assert _stream_signing_pdf(contract).status_code == 202
    queued.assert_called_once_with("contract_signing", contract.pk)
    with (
        patch("crm.services.documents.rt_documents.enabled", return_value=True),
        patch("crm.services.documents.rt_documents.contract_pdf", return_value=b"%PDF signing") as render,
    ):
        render_signing_pdf(contract)
    assert _stream_signing_pdf(contract).content == b"%PDF signing"
    assert render.call_args.kwargs["draft"] is False
    assert render.call_args.kwargs["signing"] is True
    assert cache.get(signing_pdf_key(contract)) == b"%PDF signing"
    contract.refresh_from_db()
    assert not contract.pdf_file
    before = signing_pdf_key(contract)
    contract.notes = "another edition"
    assert signing_pdf_key(contract) != before


SIGNING_LINE = "На подписании · не подписан"


@pytest.mark.django_db
def test_only_the_signing_view_says_the_contract_is_not_signed_yet(lookups, deal, seller_company):  # noqa: F811
    from crm.services.contracts import _render_contract_pdf, render_signing_pdf

    seller = _seller(seller_company, "line@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    _pending("contract", contract, seller)
    pages: list[str] = []

    class Page:
        def __init__(self, string, **_kwargs):
            pages.append(string)

        def write_pdf(self, target):
            target.write(b"%PDF page")

    with patch("crm.services.documents.rt_documents.enabled", return_value=False), patch("weasyprint.HTML", Page):
        render_signing_pdf(contract)
        # Signed: the stored file is rendered through the ordinary path.
        contract.verification_code = "SIGNED-CODE"
        contract.save(update_fields=["verification_code"])
        _render_contract_pdf(contract)

    view, final = pages
    assert SIGNING_LINE in view
    assert SIGNING_LINE not in final


def _status_line_and_the_rest(page_box):
    """Rectangles of the status line (as seen after its quarter turn) and of all other text and images of the page."""
    from weasyprint.formatting_structure import boxes

    skip, status = set(), []
    for box in page_box.descendants():
        element = getattr(box, "element", None)
        names = (element.get("class", "") if element is not None else "").split()
        if "doc-status" in names and not isinstance(box, (boxes.TextBox, boxes.LineBox)):
            cx = box.border_box_x() + box.border_width() / 2
            cy = box.border_box_y() + box.border_height() / 2
            for child in box.descendants():
                skip.add(id(child))
                if isinstance(child, boxes.TextBox):
                    x0, y0 = child.position_x, child.position_y
                    x1, y1 = x0 + child.margin_width(), y0 + child.margin_height()
                    status.append((cx + y0 - cy, cy - (x1 - cx), cx + y1 - cy, cy - (x0 - cx)))
        elif "draft-watermark" in names:
            skip.update(id(child) for child in box.descendants())
    others = [
        (b.position_x, b.position_y, b.position_x + b.margin_width(), b.position_y + b.margin_height())
        for b in page_box.descendants()
        if id(b) not in skip and isinstance(b, (boxes.TextBox, boxes.ReplacedBox))
    ]
    return status, others


@pytest.mark.django_db
@pytest.mark.parametrize("draft", [True, False])
def test_status_line_of_the_old_template_touches_nothing_on_any_page(
    lookups, deal, seller_company, draft  # noqa: F811
):
    from weasyprint import HTML

    from crm.services.contracts import _render_contract_pdf, render_signing_pdf

    seller = _seller(seller_company, "place@seller.test")
    contract = _contract(deal, _sent_quote(deal, prepared_by=seller))
    contract.notes = "Дополнительное условие поставки.\n" * 120
    contract.save(update_fields=["notes"])
    pages: list[str] = []

    class Page:
        def __init__(self, string, **_kwargs):
            pages.append(string)

        def write_pdf(self, target):
            target.write(b"%PDF page")

    with patch("crm.services.documents.rt_documents.enabled", return_value=False), patch("weasyprint.HTML", Page):
        if draft:
            _render_contract_pdf(contract)
        else:
            render_signing_pdf(contract)

    document = HTML(string=pages[0]).render()
    assert len(document.pages) >= 2
    for page in document.pages:
        status, others = _status_line_and_the_rest(page._page_box)
        assert len(status) == 1
        x0, y0, x1, y1 = status[0]
        assert x0 >= 0 and y0 >= 0 and x1 <= page.width and y1 <= page.height
        assert [r for r in others if r[0] < x1 and x0 < r[2] and r[1] < y1 and y0 < r[3]] == []


def _signing_view(user, contract):
    """GET signing-pdf as `user`: the status and the kinds of render it queued."""
    client = APIClient()
    client.force_authenticate(user)
    with patch("crm.tasks.render_document_pdf.delay") as queued:
        response = client.get(f"/api/v1/crm/contracts/{contract.pk}/signing-pdf/")
    return response.status_code, [call.args[0] for call in queued.call_args_list]


def _staff(seller_company, email, *permissions):  # noqa: F811
    user = _make_user(email)
    role = CompanyRole.objects.create(company=seller_company, name=email, permissions=list(permissions))
    _make_member(user, seller_company, roles=[role], is_primary=True)
    return user


@pytest.mark.django_db
@pytest.mark.parametrize("permission", ["deal.read", "contract.manage", "contract.sign"])
def test_reader_of_the_contract_gets_the_clean_view_while_the_request_is_open(
    lookups, deal, seller_company, permission  # noqa: F811
):
    contract = _contract(deal, _sent_quote(deal, prepared_by=_make_user("prepared@seller.test")))
    _pending("contract", contract)
    assert _signing_view(_staff(seller_company, "reader@seller.test", permission), contract) == (
        202,
        ["contract_signing"],
    )


@pytest.mark.django_db
@pytest.mark.parametrize("status", [None, Request.Status.REJECTED, Request.Status.STALE, Request.Status.SIGNED])
def test_without_an_open_request_the_usual_draft_is_given(lookups, deal, seller_company, status):  # noqa: F811
    contract = _contract(deal, _sent_quote(deal, prepared_by=_make_user("prepared@seller.test")))
    if status:
        request = _pending("contract", contract)
        request.status = status
        request.save(update_fields=["status"])
    _, queued = _signing_view(_staff(seller_company, "usual@seller.test", "contract.manage"), contract)
    assert queued == ["contract"]


@pytest.mark.django_db
def test_request_of_another_edition_does_not_open_the_clean_view(lookups, deal, seller_company):  # noqa: F811
    contract = _contract(deal, _sent_quote(deal, prepared_by=_make_user("prepared@seller.test")))
    request = _pending("contract", contract)
    Request.objects.filter(pk=request.pk).update(fingerprint="another edition")
    _, queued = _signing_view(_staff(seller_company, "edition@seller.test", "contract.sign"), contract)
    assert queued == ["contract"]


@pytest.mark.django_db
def test_clean_view_is_refused_to_staff_without_the_right_and_to_the_client(
    lookups, deal, seller_company, buyer_company  # noqa: F811
):
    contract = _contract(deal, _sent_quote(deal, prepared_by=_make_user("prepared@seller.test")))
    _pending("contract", contract)
    supply = _staff(seller_company, "supply@seller.test", "supply.manage")
    client_account = _make_user("account@buyer.test")
    _make_member(client_account, buyer_company, is_primary=True)
    assert _signing_view(supply, contract) == (403, [])
    assert _signing_view(client_account, contract) == (403, [])


@pytest.mark.django_db
def test_clean_view_refuses_when_the_cache_is_down(lookups, deal, seller_company, monkeypatch):  # noqa: F811
    from core import cache as rt_cache

    # The failure below trips the breaker for some seconds: put it back, or the next tests of this worker see no cache.
    for key in ("down_until", "down"):
        monkeypatch.setitem(rt_cache._state, key, rt_cache._state[key])
    contract = _contract(deal, _sent_quote(deal, prepared_by=_make_user("prepared@seller.test")))
    _pending("contract", contract)
    user = _staff(seller_company, "down@seller.test", "contract.sign")
    with patch("django.core.cache.backends.redis.RedisCache.get", side_effect=OSError("down")):
        assert _signing_view(user, contract) == (503, [])


def _file_of(user, contract, address="download-pdf"):
    """GET the contract file as `user`: status, body and the kinds of render it queued."""
    client = APIClient()
    client.force_authenticate(user)
    with patch("crm.tasks.render_document_pdf.delay") as queued:
        response = client.get(f"/api/v1/crm/contracts/{contract.pk}/{address}/")
    body = b""
    if response.status_code == 200:
        body = b"".join(response.streaming_content) if response.streaming else response.content
    return response.status_code, body, [call.args[0] for call in queued.call_args_list]


@pytest.mark.django_db
@pytest.mark.parametrize("visas_given", [False, True])
@pytest.mark.parametrize("permission", ["contract.sign", "finance.view", "deal.read"])
def test_an_employee_downloads_the_same_file_as_the_window_shows(
    lookups, deal, seller_company, permission, visas_given  # noqa: F811
):
    """SIGN-NEXT-2: one file by status. On visas and on signing the card button gives the numbered contract with the
    status line, not the stored «ПРОЕКТ» draft."""
    contract = _contract(deal, _sent_quote(deal, prepared_by=_make_user("prepared@seller.test")))
    contract.pdf_file.save("draft.pdf", ContentFile(b"%PDF draft"), save=True)
    request = _pending("contract", contract)
    if visas_given:
        request.visas = [{"permission": "approvals.visa_legal", "label": "x", "role": "x", "status": "approved"}]
        request.save(update_fields=["visas"])
    user = _staff(seller_company, "card@seller.test", permission)

    assert _file_of(user, contract) == (202, b"", ["contract_signing"])
    cache.set(signing_pdf_key(contract), b"%PDF signing", 60)
    assert _file_of(user, contract) == (200, b"%PDF signing", [])


@pytest.mark.django_db
def test_the_client_downloads_the_stored_file_while_the_contract_is_on_route(
    lookups, deal, seller_company, buyer_company  # noqa: F811
):
    contract = _contract(deal, _sent_quote(deal, prepared_by=_make_user("prepared@seller.test")))
    contract.pdf_file.save("draft.pdf", ContentFile(b"%PDF draft"), save=True)
    _pending("contract", contract)
    cache.set(signing_pdf_key(contract), b"%PDF signing", 60)
    account = _make_user("account@buyer.test")
    _make_member(account, buyer_company, is_primary=True)
    with patch("crm.views.billing._pdf_is_stale", return_value=False):
        status, body, _ = _file_of(account, contract)
    assert (status, body) == (200, b"%PDF draft")


@pytest.mark.django_db
@pytest.mark.parametrize("status", [None, Request.Status.REJECTED, Request.Status.SIGNED])
def test_without_an_open_request_the_card_gives_the_stored_file(lookups, deal, seller_company, status):  # noqa: F811
    contract = _contract(deal, _sent_quote(deal, prepared_by=_make_user("prepared@seller.test")))
    contract.pdf_file.save("stored.pdf", ContentFile(b"%PDF stored"), save=True)
    if status:
        request = _pending("contract", contract)
        request.status = status
        request.save(update_fields=["status"])
    cache.set(signing_pdf_key(contract), b"%PDF signing", 60)
    with patch("crm.views.billing._pdf_is_stale", return_value=False):
        assert _file_of(_staff(seller_company, "stored@seller.test", "contract.manage"), contract) == (
            200,
            b"%PDF stored",
            [],
        )
