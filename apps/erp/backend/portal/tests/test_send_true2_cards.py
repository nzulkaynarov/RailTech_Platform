# flake8: noqa: F811  (fixtures are imported from sibling tests)
"""SEND-TRUE-2: письмо партнёру о решении по карточке — состояние на карточке и отказ тому, кто решил."""

import pytest
from integration.tests.test_bus_wiring import crm_event, inline_queue, signed_post  # noqa: F401
from portal.tests.test_part3_review_queue import ITEMS, desk  # noqa: F401

from core.models import EmailLog
from notifications.models import Notification

pytestmark = pytest.mark.django_db


def _return(desk, capture):
    card = desk["cards"]["review"]
    with capture(execute=True):
        response = desk["supply_api"].post(f"{ITEMS}{card.pk}/return/", {"reason": "Нужны фото"}, format="json")
    assert response.status_code == 200, response.content
    return card


def _mail(desk, card):
    return desk["supply_api"].get(f"{ITEMS}{card.pk}/").json()["partner_letter"]["mail"]


def _report(inline_queue, short, log, card, actor, **data):
    envelope = crm_event(short)
    envelope["data"] = {
        "requester": "erp",
        "request_key": f"erp:email_log:{log.pk}",
        "purpose": "partner_card_returned",
        "ref": {"kind": "partner_card", "id": f"{card.pk}:{actor.pk}"},
        "email_log_id": 1,
        **({"sent_at": envelope["time"]} if short == "mail.sent" else {"failed_at": envelope["time"]}),
        **data,
    }
    with inline_queue(execute=True):
        assert signed_post(envelope).status_code == 200


def test_the_decision_letter_goes_queued_accepted_refused_and_tells_the_decider_once(
    desk, inline_queue, django_capture_on_commit_callbacks, settings
):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    card = _return(desk, django_capture_on_commit_callbacks)
    assert _mail(desk, card) == {"state": "queued", "reason": None}
    log = EmailLog.objects.get(template="partner_card_returned")

    _report(inline_queue, "mail.sent", log, card, desk["supply"])
    assert _mail(desk, card) == {"state": "sent", "reason": None}

    for _ in range(2):  # повтор отчёта второй строки в колокольчике не даёт
        _report(inline_queue, "mail.failed", log, card, desk["supply"], reason="mailbox_full")
    assert _mail(desk, card) == {"state": "failed", "reason": "mailbox_full"}
    (bell,) = Notification.objects.filter(event_code="partner_card.email_failed")
    assert bell.user_id == desk["supply"].pk
    assert bell.link == f"/erp/catalog?part=items&item={card.pk}"
    assert card.name in bell.title and "в кабинете" in bell.message
