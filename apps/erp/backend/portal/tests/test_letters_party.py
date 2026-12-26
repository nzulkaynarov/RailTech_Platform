"""A letter is shown only to the company that is its addressee (outgoing) or its sender (incoming), ADR-0026 p. 2.

The deal is an attribute of the letter, never the source of its owner.
"""

from __future__ import annotations

import uuid

import pytest
from integration.tests.world import make_company, make_deal
from portal.models import LetterDirection, LetterState, PortalLetter
from portal.services import letters
from portal.tests.test_letters_projection import incoming, outgoing

pytestmark = pytest.mark.django_db

API = "/api/portal/v1"


def _two_companies():
    first = make_company(inn="300000777")
    second = make_company(name="Second addressee", inn="200000001", crm_client_id=None)
    return first, second


def _to(company=None, *, inn=None, deal=None, doc_id=None, reply_to=None) -> dict:
    data = outgoing(deal=deal, inn=inn, doc_id=doc_id, reply_to=reply_to)
    if company is not None:
        data["document"]["letter"]["recipient"]["erp_company_id"] = company.pk
    return data


def test_outgoing_letter_goes_to_the_addressee_not_to_the_deal_company():
    first, second = _two_companies()
    letters.apply_document_registered(_to(inn=second.inn, deal=make_deal(first)))
    assert not PortalLetter.objects.filter(company=first).exists()
    row = PortalLetter.objects.get(company=second)
    assert row.deal_id is None


def test_outgoing_addressee_link_wins_over_inn():
    first, second = _two_companies()
    letters.apply_document_registered(_to(second, inn=first.inn))
    assert PortalLetter.objects.get().company == second


def test_outgoing_text_only_addressee_is_not_shown_to_anyone():
    first, _ = _two_companies()
    outcome = letters.apply_document_registered(_to(deal=make_deal(first)))
    assert outcome.reason == "no_company"
    assert not PortalLetter.objects.exists()


def test_outgoing_to_the_deal_company_keeps_the_deal():
    first, _ = _two_companies()
    deal = make_deal(first)
    letters.apply_document_registered(_to(first, deal=deal))
    row = PortalLetter.objects.get()
    assert (row.company, row.deal_id) == (first, deal.pk)


def test_incoming_from_a_third_party_is_not_shown_to_the_deal_company():
    first, second = _two_companies()
    deal = make_deal(first)
    letters.apply_letter_registered(incoming(deal=deal, inn=second.inn))
    assert not PortalLetter.objects.filter(company=first).exists()
    assert PortalLetter.objects.get(company=second).deal_id is None
    assert letters.apply_letter_registered(incoming(deal=deal, inn=None)).reason == "no_company"
    assert PortalLetter.objects.count() == 1


def test_incoming_born_from_the_company_request_stays_with_the_company():
    """EDS registers the letter of a request with the request company in `links.erp_company_id` (no INN needed)."""
    first, _ = _two_companies()
    deal = make_deal(first)
    letters.apply_letter_registered(incoming(deal=deal, company=first, inn=None))
    row = PortalLetter.objects.get()
    assert (row.company, row.deal_id) == (first, deal.pk)


def test_redelivery_moves_or_removes_the_row_and_reopens_the_incoming_letter():
    first, second = _two_companies()
    letter_id, doc_id = str(uuid.uuid4()), str(uuid.uuid4())
    letters.apply_letter_registered(incoming(company=first, letter_id=letter_id))
    reply_to = {"eds_letter_id": letter_id, "number": "IN-104/26"}
    letters.apply_document_registered(_to(first, doc_id=doc_id, reply_to=reply_to))
    received = PortalLetter.objects.get(direction=LetterDirection.IN)
    assert received.state == LetterState.ANSWERED

    letters.apply_document_registered(_to(second, doc_id=doc_id, reply_to=reply_to))
    assert PortalLetter.objects.get(eds_id=doc_id).company == second
    received.refresh_from_db()
    assert (received.state, received.reply_number) == (LetterState.REGISTERED, "")

    letters.apply_document_registered(_to(first, doc_id=doc_id, reply_to=reply_to))
    assert letters.apply_document_registered(_to(doc_id=doc_id, reply_to=reply_to)).reason == "no_company"
    assert not PortalLetter.objects.filter(eds_id=doc_id).exists()
    received.refresh_from_db()
    assert (received.state, received.reply_number) == (LetterState.REGISTERED, "")

    assert letters.apply_letter_registered(incoming(letter_id=letter_id)).reason == "no_company"
    assert not PortalLetter.objects.exists()


def test_answer_to_another_company_does_not_close_the_incoming_letter():
    first, second = _two_companies()
    letter_id = str(uuid.uuid4())
    letters.apply_letter_registered(incoming(company=first, letter_id=letter_id))
    letters.apply_document_registered(
        _to(second, deal=make_deal(first), reply_to={"eds_letter_id": letter_id, "number": "IN-104/26"})
    )
    assert PortalLetter.objects.get(eds_id=letter_id).state == LetterState.REGISTERED


def test_another_company_gets_404_for_the_letter_and_its_file(portal_client, client_company, other_company):
    """The session company is checked on the card and on the file, also after the row has moved to another company."""
    doc_id = str(uuid.uuid4())
    letters.apply_document_registered(_to(client_company, doc_id=doc_id))
    pk = PortalLetter.objects.get().pk
    assert portal_client.get(f"{API}/letters/{pk}").status_code == 200
    letters.apply_document_registered(_to(other_company, doc_id=doc_id))
    assert portal_client.get(f"{API}/letters/{pk}").status_code == 404
    assert portal_client.get(f"{API}/letters/{pk}/file").status_code == 404
    assert portal_client.get(f"{API}/letters").json() == []


def test_reply_number_is_shown_only_to_the_company_of_the_incoming_letter(portal_client, client_company, other_company):
    """An answer addressed to another company does not carry the incoming number of the first company there."""
    letter_id, doc_id = str(uuid.uuid4()), str(uuid.uuid4())
    reply_to = {"eds_letter_id": letter_id, "number": "IN-104/26"}
    letters.apply_letter_registered(incoming(company=other_company, letter_id=letter_id))
    letters.apply_document_registered(_to(client_company, doc_id=doc_id, reply_to=reply_to))
    row = PortalLetter.objects.get(eds_id=doc_id)
    assert portal_client.get(f"{API}/letters/{row.pk}").json()["reply_number"] is None
    assert [r["reply_number"] for r in portal_client.get(f"{API}/letters").json()] == [None]


def test_reply_number_is_shown_when_the_incoming_letter_is_the_company_own(portal_client, client_company):
    letter_id, doc_id = str(uuid.uuid4()), str(uuid.uuid4())
    reply_to = {"eds_letter_id": letter_id, "number": "IN-104/26"}
    # the answer may arrive before the incoming letter is in the Cabinet: the number appears once it is
    letters.apply_document_registered(_to(client_company, doc_id=doc_id, reply_to=reply_to))
    row = PortalLetter.objects.get(eds_id=doc_id)
    assert portal_client.get(f"{API}/letters/{row.pk}").json()["reply_number"] is None
    letters.apply_letter_registered(incoming(company=client_company, letter_id=letter_id))
    assert portal_client.get(f"{API}/letters/{row.pk}").json()["reply_number"] == "IN-104/26"
