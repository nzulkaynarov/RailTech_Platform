# flake8: noqa: F811
"""«Ссылка клиента в Кабинете» у договора, счёта и акта для сотрудника (ДК-3б).

Факт, из которого выводится состояние: у каждой ссылки — `revoked_at`, срок и видимость документа; отзыв гасит ссылки
ЭТОГО документа у всех получателей и пишет событие в журнал сделки; чужие документы не затрагиваются; право — то же, что
на отправку документа; адрес получателя наружу — только замаскированный.
"""

from __future__ import annotations

from datetime import date as _date
from types import SimpleNamespace

import pytest
from django.utils import timezone
from portal.models import DocumentLink
from portal.services import doc_links

# Фикстуры документов и окружения — из соседнего набора ДК-3.
from portal.tests.test_doc_links_kinds import (  # noqa: F401 — фикстуры pytest
    _env,
    act,
    contract,
    deal,
    invoice,
    mint,
    quote,
)
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import CompanyMember, CustomUser, WorkspaceRole
from accounts.services.roles import ensure_default_company_roles
from crm.models import ActivityLog
from notifications.models import Notification

_SENT_ON = _date(2026, 1, 1)  # the invoice was sent to the client through the «Отправка» window

pytestmark = pytest.mark.django_db


def _set_status(doc, code):
    status_field = doc._meta.get_field("status")
    status, _ = status_field.related_model.objects.get_or_create(code=code, defaults={"name": code})
    doc.status = status
    doc.save(update_fields=["status"])


URL = {"contract": "contracts", "invoice": "invoices", "act": "acts"}
#: Роль, которая отправляет документ этого вида (`required_permissions` вьюхи).
SENDER_ROLE = {"contract": "HEAD", "invoice": "HEAD", "act": "HEAD"}


def _staff(seller_company, email, role_code):
    user = CustomUser.objects.create_user(email=email, username=email, password="x")
    ws, _ = WorkspaceRole.objects.get_or_create(code="MEMBER", defaults={"name": "Member", "sort_order": 10})
    member = CompanyMember.objects.create(user=user, company=seller_company, role=ws, is_active=True, is_primary=True)
    member.company_roles.add(ensure_default_company_roles(seller_company)[role_code])
    return user


def _api(user):
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return api


@pytest.fixture
def sender(seller_company):
    return _api(_staff(seller_company, "head@seller.test", "HEAD"))


@pytest.fixture
def viewer(seller_company):
    return _api(_staff(seller_company, "viewer@seller.test", "VIEWER"))


def _url(kind, doc, tail):
    return f"/api/v1/crm/{URL[kind]}/{doc.pk}/{tail}/"


KINDS = ["contract", "invoice", "act"]


@pytest.mark.parametrize("kind", KINDS)
def test_the_list_shows_every_recipient_masked(kind, request, sender, client_contact):
    doc = request.getfixturevalue(kind)
    mint(kind, doc)
    mint(kind, doc, email="second@other.example.uz", name="Второй")
    response = sender.get(_url(kind, doc, "client-links"))
    assert response.status_code == 200
    body = response.json()
    hints = sorted(row["recipient_hint"] for row in body["links"])
    assert hints == ["a***@example.uz", "s***@other.example.uz"]
    assert "azamat.client" not in response.content.decode() and "second@" not in response.content.decode()
    assert {row["state"] for row in body["links"]} == {"active"} and body["can_revoke"] is True
    assert all(row["first_opened_at"] is None for row in body["links"])


@pytest.mark.parametrize("kind", KINDS)
def test_revoke_kills_only_this_documents_links(kind, request, sender, contract, invoice, act):
    doc = request.getfixturevalue(kind)
    mint(kind, doc)
    mint(kind, doc, email="second@other.example.uz")
    others = [(k, request.getfixturevalue(k)) for k in KINDS if k != kind]
    for other_kind, other in others:
        mint(other_kind, other)
    response = sender.post(_url(kind, doc, "revoke-client-links"))
    assert response.status_code == 200
    body = response.json()
    assert {row["state"] for row in body["links"]} == {"revoked"} and body["can_revoke"] is False
    assert not DocumentLink.objects.filter(kind=kind, revoked_at__isnull=True).exists()
    assert DocumentLink.objects.filter(revoked_at__isnull=True).count() == len(others)  # чужие живы


def test_revoke_does_not_touch_the_same_kind_of_another_document(sender, invoice, deal):
    from crm.models import Invoice

    twin = Invoice.objects.create(
        deal=deal, contract=invoice.contract, number="INV-2", status=invoice.status, sent_to_client_at=_SENT_ON
    )
    mint("invoice", invoice)
    mint("invoice", twin)
    sender.post(_url("invoice", invoice, "revoke-client-links"))
    assert DocumentLink.objects.get(invoice=invoice).revoked_at is not None
    assert DocumentLink.objects.get(invoice=twin).revoked_at is None


@pytest.mark.parametrize("kind", KINDS)
def test_revoke_writes_the_journal_event_once(kind, request, sender):
    doc = request.getfixturevalue(kind)
    mint(kind, doc)
    sender.post(_url(kind, doc, "revoke-client-links"))
    sender.post(_url(kind, doc, "revoke-client-links"))  # повтор — без второй записи
    rows = ActivityLog.objects.filter(entity_type=kind, entity_id=doc.pk, event_code=f"{kind}.link_revoked")
    assert rows.count() == 1 and rows.get().user_id is not None


@pytest.mark.parametrize("kind", KINDS)
def test_a_revoked_link_answers_gone(kind, request, sender):
    from portal.tests.test_doc_links import open_

    doc = request.getfixturevalue(kind)
    _, raw = mint(kind, doc)
    assert open_(raw).status_code == 200
    sender.post(_url(kind, doc, "revoke-client-links"))
    assert open_(raw).status_code == 410


@pytest.mark.parametrize("kind", KINDS)
def test_without_the_right_to_send_the_list_and_the_revoke_are_403(kind, request, viewer):
    doc = request.getfixturevalue(kind)
    link, _ = mint(kind, doc)
    assert viewer.get(_url(kind, doc, "client-links")).status_code == 403
    assert viewer.post(_url(kind, doc, "revoke-client-links")).status_code == 403
    link.refresh_from_db()
    assert link.revoked_at is None


@pytest.mark.parametrize("kind", KINDS)
def test_anonymous_is_refused(kind, request):
    doc = request.getfixturevalue(kind)
    assert APIClient().get(_url(kind, doc, "client-links")).status_code in (401, 403)


def test_the_state_follows_the_facts_not_the_row(invoice):
    link, _ = mint("invoice", invoice)
    assert doc_links.document_link_rows("invoice", invoice)[0]["state"] == "active"
    link.expires_at = link.created_at.replace(year=2000)
    link.save()
    assert doc_links.document_link_rows("invoice", invoice)[0]["state"] == "expired"


# ── WAY-OUT-3: what the closed link asks for ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", KINDS)
def test_a_corrected_address_stops_the_call_to_send_again(kind, request, sender, client_contact):
    """The letter went to the wrong person, the link was revoked, the document was sent to the right one."""
    doc = request.getfixturevalue(kind)
    mint(kind, doc, email="wrong@other.example.uz", name="Wrong")
    assert sender.post(_url(kind, doc, "revoke-client-links")).status_code == 200
    due = sender.get(_url(kind, doc, "client-links")).json()["links"]
    assert [link["resend_due"] for link in due] == [True]

    mint(kind, doc)

    links = sender.get(_url(kind, doc, "client-links")).json()["links"]
    assert [(link["state"], link["resend_due"]) for link in links] == [("active", False), ("revoked", False)]


def test_a_send_to_the_corrected_address_answers_a_locked_out_link(invoice, client_contact):
    """DOC-ADDRESS-1: the same person at a new address is the same recipient."""
    locked, _raw = mint("invoice", invoice)
    DocumentLink.objects.filter(pk=locked.pk).update(revoked_at=timezone.now())  # no `revoked_by`: the lock-out
    client_contact.email = "right@new.example.uz"
    client_contact.save()
    invoice.deal.refresh_from_db()
    mint("invoice", invoice, email="right@new.example.uz")

    assert [row["resend_due"] for row in doc_links.document_link_rows("invoice", invoice)] == [False, False]


def test_a_send_to_the_same_address_answers_whatever_card_stood_behind_it(invoice, client_company):
    """The first link went to a bare address, the person became a contact, then the card was made anew."""
    from parties.models import Contact

    email = "finance@new.example.uz"
    past = timezone.now() - timezone.timedelta(days=1)
    guest, _raw = mint("invoice", invoice, email=email)
    first = Contact.objects.create(company=client_company, name="Finance", email=email)
    second_link, _raw = mint("invoice", invoice, email=email)
    assert guest.contact is None and second_link.contact == first
    DocumentLink.objects.filter(pk__in=[guest.pk, second_link.pk]).update(expires_at=past)
    first.archived_at = timezone.now()
    first.save()
    Contact.objects.create(company=client_company, name="Finance", email=email)
    mint("invoice", invoice, email=email)

    assert [row["resend_due"] for row in doc_links.document_link_rows("invoice", invoice)] == [False] * 3


def test_a_locked_out_recipient_stays_due_while_another_one_has_a_link(invoice, client_contact):
    locked, _raw = mint("invoice", invoice)
    mint("invoice", invoice, email="second@other.example.uz", name="Second")
    DocumentLink.objects.filter(pk=locked.pk).update(revoked_at=timezone.now())  # no `revoked_by`: the lock-out
    due = {row["id"]: row["resend_due"] for row in doc_links.document_link_rows("invoice", invoice)}
    assert due[locked.pk] is True


@pytest.mark.parametrize(
    ("kind", "status_code", "advice", "open_work"),
    [
        ("act", None, "Отправьте документ повторно.", None),
        ("act", "SIGNED", "Документ уже подписан — отправлять не нужно.", False),
        ("contract", "SIGNED", "Документ уже подписан — отправлять не нужно.", False),
        ("invoice", "CANCELLED", "Отправить этот документ уже нельзя — действий не требуется.", False),
    ],
)
def test_the_closed_link_row_asks_only_for_what_can_be_done(kind, status_code, advice, open_work, request, sender):
    doc = request.getfixturevalue(kind)
    link, _raw = mint(kind, doc)
    head = CustomUser.objects.get(email="head@seller.test")
    DocumentLink.objects.filter(pk=link.pk).update(created_by=head)
    if status_code:
        _set_status(doc, status_code)
    link = DocumentLink.objects.get(pk=link.pk)

    doc_links._tell_sender_link_closed(link)

    row = Notification.objects.get(event_code=f"{kind}.link_closed")
    assert row.message.endswith(advice)
    served = sender.get("/api/v1/notifications/").json()
    found = next(item for item in served.get("results", served) if item["id"] == row.pk)
    assert found["open_work"] is open_work


@pytest.mark.parametrize(
    ("kind", "status_code", "reason", "possible"),
    [
        ("contract", "DRAFT", None, True),  # revised after a rejection: goes to the client once more
        ("contract", "REJECTED", None, True),
        ("contract", "PENDING_CLIENT", None, True),
        ("contract", "PENDING_MANAGER", None, False),  # accepted by the client: only our signature is left
        ("contract", "SIGNED", None, False),
        ("invoice", "ISSUED", None, True),
        ("invoice", "PAID", None, True),  # a paid invoice can still be sent
        ("invoice", "CANCELLED", None, False),
        ("act", "ISSUED", None, True),
        ("act", "DRAFT", "Wrong amount", True),  # returned by the client: issued again
        ("act", "DRAFT", "", False),
        ("act", "SIGNED", None, False),
    ],
)
def test_the_list_says_whether_a_new_link_can_still_be_issued(kind, status_code, reason, possible, request, sender):
    doc = request.getfixturevalue(kind)
    mint(kind, doc)
    _set_status(doc, status_code)
    if reason is not None:
        type(doc).objects.filter(pk=doc.pk).update(rejection_reason=reason)

    assert sender.get(_url(kind, doc, "client-links")).json()["new_link_possible"] is possible
    assert sender.post(_url(kind, doc, "revoke-client-links")).json()["new_link_possible"] is possible


@pytest.mark.parametrize(
    ("kind", "status", "possible"),
    [
        ("supplier_order", "sent", True),
        ("supplier_order", "confirmed", False),
        ("price_request", "sent", False),  # never sent twice
    ],
)
def test_partner_documents_say_whether_a_new_link_can_be_issued(kind, status, possible):
    assert doc_links.new_link_possible(kind, SimpleNamespace(status=status)) is possible
