"""ЦЕНА-П: принять КП после `valid_until` нельзя ни одним путём (QUOTE_EXPIRED), даже пока ночная задача не перевела его в
«истекло». Срок считается по местной дате компании: в последний день принять можно, на следующий — нельзя."""

from __future__ import annotations

import datetime

import pytest
from django.utils import timezone

from crm.constants import QuoteStatusCode
from crm.models import Contract, Quote
from crm.services.quotes import QuoteLifecycleService
from crm.services.quotes.lifecycle_accept import QuoteExpiredError, perform_quote_acceptance
from crm.tests.projects_world import pw  # noqa: F401
from crm.tests.test_public_quote_page_wave_a import _extract_code, _make_sent_quote, _url, lookups  # noqa: F401
from crm.tests.test_quote_client_decision import body, post, sent_quote
from sourcing.models import Attachment

pytestmark = pytest.mark.django_db


def _expire(quote, valid_until=None):
    valid_until = valid_until or timezone.localdate() - datetime.timedelta(days=1)
    Quote.objects.filter(pk=quote.pk).update(valid_until=valid_until)
    quote.refresh_from_db()
    return quote


def _still_sent(quote):
    quote.refresh_from_db()
    assert quote.status.code == QuoteStatusCode.SENT and quote.approved_at is None
    assert not Contract.objects.filter(quote=quote).exists()


def test_core_refuses_after_valid_until_and_allows_the_last_day(pw):  # noqa: F811
    quote = _expire(sent_quote(pw))
    with pytest.raises(QuoteExpiredError):
        perform_quote_acceptance(quote.pk, contact_email="i@client.uz")
    _still_sent(quote)
    _expire(quote, timezone.localdate())
    assert perform_quote_acceptance(quote.pk, contact_email="i@client.uz").status.code == QuoteStatusCode.APPROVED


def test_registered_buyer_path_is_refused(pw):  # noqa: F811
    quote = _expire(sent_quote(pw))
    with pytest.raises(QuoteExpiredError):
        QuoteLifecycleService.approve_quote(quote.pk, pw.manager)
    _still_sent(quote)


def test_staff_records_acceptance_after_expiry_is_409_and_writes_nothing(pw):  # noqa: F811
    quote = _expire(sent_quote(pw))
    response = post(pw.manager, quote, body())
    assert response.status_code == 409 and response.json()["detail"] == "QUOTE_EXPIRED"
    _still_sent(quote)
    assert not Attachment.objects.filter(quote=quote).exists(), "файл подтверждения не сохраняется"
    assert post(pw.manager, quote, body("reject")).status_code == 200, "отказ от просроченного КП остаётся возможным"


def test_code_path_of_public_page_and_portal_is_refused(lookups):  # noqa: F811
    from django.core import mail
    from rest_framework.test import APIClient

    from crm.services.public_page import verify_code_and_accept

    quote, _ = _make_sent_quote(token="tok_expired_race")
    client = APIClient()
    client.post(_url(quote, "request-code/"), SERVER_NAME="localhost")
    code = _extract_code(mail.outbox[0])
    _expire(quote)  # срок вышел между проверкой ссылки и акцептом (окно гонки)
    accepted, error = verify_code_and_accept(quote, code, request_ip="10.0.0.1")
    assert accepted is None and error == "QUOTE_EXPIRED"
    _still_sent(quote)


def test_portal_doc_link_accept_is_409_quote_expired(pw):  # noqa: F811
    from portal.exceptions import PortalConflict
    from portal.views_doclinks import accept_quote

    quote = _expire(sent_quote(pw))
    contact = type("C", (), {"email": "i@client.uz"})()
    with pytest.raises(PortalConflict) as raised:
        accept_quote(quote, contact, "10.0.0.1")
    assert raised.value.detail == "QUOTE_EXPIRED" and raised.value.status_code == 409
    _still_sent(quote)
