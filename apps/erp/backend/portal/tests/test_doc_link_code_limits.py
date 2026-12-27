"""SEC-CODE-1: wrong codes of a document link are counted for the whole life of the link, then the link is revoked.

A new code does not give tries back; the sender sees the revoked link and the reason in the deal history and sends the
document again; the recipient stays among the recipients of the deal.
"""

from __future__ import annotations

import threading
from datetime import timedelta
from unittest import mock

import pytest
from django.db import connection
from django.utils import timezone
from portal.exceptions import PortalGone, PortalTooManyRequests, PortalValidationError
from portal.models import DocumentLinkEvent, PortalSession
from portal.services import doc_links
from portal.tests.test_doc_links import _env, minted, open_, post, quote, sent_code, wrong  # noqa: F401 - fixtures

from accounts.models import CustomUser
from crm.models import ActivityLog
from notifications.models import Notification

pytestmark = pytest.mark.django_db


def spend(raw, times):
    """`times` wrong entries: a new code before every four, hours apart so no hourly limit is in the way."""
    start = timezone.now()
    answers, code = [], None
    for number in range(times):
        with mock.patch("django.utils.timezone.now", return_value=start + timedelta(hours=number // 4)):
            if number % 4 == 0:
                assert post("code", {"token": raw}, REMOTE_ADDR=f"198.51.100.{number + 1}").status_code == 202
                code = sent_code()
            answers.append(post("verify", {"token": raw, "code": wrong(code)}, REMOTE_ADDR=f"203.0.113.{number + 1}"))
    return answers


def test_new_codes_do_not_give_tries_back_and_the_link_is_revoked(minted):  # noqa: F811
    link, raw = minted
    answers = spend(raw, doc_links.CODE_MAX_WRONG_PER_LINK)

    assert {a.data["detail"] for a in answers[:-1]} == {"LOGIN_CODE_INVALID"}
    assert (answers[-1].status_code, answers[-1].data["detail"]) == (410, "DOC_LINK_REVOKED")
    link.refresh_from_db()
    assert link.revoked_at is not None and link.revoked_by is None
    assert open_(raw).data["detail"] == "DOC_LINK_REVOKED"
    assert post("code", {"token": raw}).data["detail"] == "DOC_LINK_REVOKED"
    assert not PortalSession.objects.exists()


def test_the_sender_sees_the_revoked_row_and_the_reason_and_sends_again(quote, minted, client_contact):  # noqa: F811
    link, raw = minted
    sender = CustomUser.objects.create_user(email="seller@codes.test", username="seller@codes.test", password="x")
    quote.deal.manager = sender
    quote.deal.save(update_fields=["manager"])
    spend(raw, doc_links.CODE_MAX_WRONG_PER_LINK)

    assert [row["state"] for row in doc_links.document_link_rows("quote", quote)] == ["revoked"]
    entry = ActivityLog.objects.get(event_code="quote.link_closed")
    assert entry.entity_id == quote.pk
    assert DocumentLinkEvent.objects.filter(link=link, event="revoked", action="wrong_codes").count() == 1
    assert client_contact.pk in doc_links.document_contact_ids(quote.deal)
    rows = Notification.objects.filter(event_code="quote.link_closed")
    assert [(row.user_id, row.event_params) for row in rows] == [
        (quote.deal.manager_id, {"number": "КП-2026-001", "doc_id": quote.pk})
    ]
    fresh, fresh_raw = doc_links.mint_quote_link(quote)
    assert post("code", {"token": fresh_raw}).status_code == 202
    assert post("verify", {"token": fresh_raw, "code": sent_code()}).status_code == 200


def test_a_right_code_still_works_after_a_few_mistakes(minted):  # noqa: F811
    _link, raw = minted
    spend(raw, 4)
    with mock.patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(hours=2)):
        assert post("code", {"token": raw}).status_code == 202
        assert post("verify", {"token": raw, "code": sent_code()}).status_code == 200


@pytest.mark.django_db(transaction=True)
def test_parallel_tries_do_not_go_over_the_bound_of_the_link(minted, monkeypatch):  # noqa: F811
    """One try is left and eight arrive at once: exactly one code is compared, the rest meet the revoked link."""
    link, raw = minted
    assert post("code", {"token": raw}).status_code == 202
    code = sent_code()
    for _ in range(doc_links.CODE_MAX_WRONG_PER_LINK - 1):
        doc_links.record_event(link, DocumentLinkEvent.Event.CODE_FAILED)

    original = doc_links.record_event
    gate = threading.Barrier(2)

    def slow_record(link_, event, **kwargs):
        if event == DocumentLinkEvent.Event.CODE_FAILED:
            try:
                gate.wait(timeout=1)
            except threading.BrokenBarrierError:
                pass
        original(link_, event, **kwargs)

    monkeypatch.setattr(doc_links, "record_event", slow_record)
    outcomes = []

    def run():
        try:
            doc_links.verify_code(doc_links.find_link(raw), wrong(code))
        except (PortalGone, PortalValidationError, PortalTooManyRequests) as exc:
            outcomes.append(str(exc.detail))
        finally:
            connection.close()

    threads = [threading.Thread(target=run) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert outcomes == ["DOC_LINK_REVOKED"] * 8
    failed = DocumentLinkEvent.objects.filter(link=link, event=DocumentLinkEvent.Event.CODE_FAILED)
    assert failed.count() == doc_links.CODE_MAX_WRONG_PER_LINK
