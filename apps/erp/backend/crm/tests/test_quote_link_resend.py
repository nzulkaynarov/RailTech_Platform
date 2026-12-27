# flake8: noqa: F811
"""WAY-OUT-3: a sent quote whose client link was revoked can be sent again, and gets a new link."""

from __future__ import annotations

import pytest
from portal.models import DocumentLink
from portal.services import doc_links

# Fixtures and helpers of the «Отправка» window set.
from crm.models import ActivityLog
from crm.tests.test_eds_quote_approval import _api
from crm.tests.test_quote_item_docs import _attach_pdf, _capture, _ready, qworld, stand  # noqa: F401 — pytest fixtures

pytestmark = pytest.mark.django_db


def _send(world, quote, monkeypatch):
    from crm import tasks

    monkeypatch.setattr(tasks.send_quote_email, "delay", lambda quote_id: None)
    response = _api(world["calc"]).post(f"/api/v1/crm/quotes/{quote.pk}/deliver/", {"channel": "email"}, format="json")
    assert response.status_code == 200, response.content
    tasks.send_quote_email.apply(args=[quote.pk])


@pytest.mark.parametrize("how", ["by_hand", "wrong_codes"])
def test_resend_after_revoke_mints_a_new_link_and_keeps_the_old_one_revoked(how, qworld, stand, monkeypatch):
    _capture(monkeypatch)
    quote = _ready(qworld, stand["quote"])
    _attach_pdf(quote)
    _send(qworld, quote, monkeypatch)
    # the first send issues two links for one recipient: the `quote.sent` event's (SEC-ERP-2) and the letter's
    old = list(DocumentLink.objects.filter(quote=quote).order_by("-pk"))
    if how == "by_hand":
        response = _api(qworld["calc"]).post(f"/api/v1/crm/quotes/{quote.pk}/revoke-public-link/")
        assert response.status_code == 200, response.content
    else:
        doc_links._close_after_wrong_codes(old[0])
    card = _api(qworld["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert card["client_link"]["state"] == "revoked" and card["can_send"] is True

    _send(qworld, quote, monkeypatch)

    for link in old:
        link.refresh_from_db()
        assert doc_links.link_gone_reason(link) == "revoked"
    fresh = DocumentLink.objects.exclude(pk__in=[link.pk for link in old]).get(quote=quote)
    assert doc_links.link_gone_reason(fresh) is None
    assert ActivityLog.objects.filter(event_code="quote.delivered", entity_id=quote.pk).count() == 2
    card = _api(qworld["calc"]).get(f"/api/v1/crm/quotes/{quote.pk}/").json()
    assert card["client_link"]["state"] == "active"
