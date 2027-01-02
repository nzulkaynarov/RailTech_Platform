# flake8: noqa: F811  (fixtures are imported from sibling tests)
"""SEND-TRUE-2: письмо со счётом и актом — состояние на карточке и отказ тому, кто отправил."""

from unittest.mock import patch

import pytest
from django.utils import timezone
from integration.tests.test_bus_wiring import crm_event, inline_queue, signed_post  # noqa: F401
from portal.models_doclink import DocumentLink
from portal.services import letter_state

from core.models import EmailLog
from crm.services import outbox
from crm.services.invoice_lifecycle import send_invoice
from crm.tests.projects_world import api
from crm.tests.test_action_notification_recipients import _with_role
from crm.tests.test_post_contract_emails import _invoice, contacts, lookups, world  # noqa: F401
from notifications.models import Notification

pytestmark = pytest.mark.django_db


@pytest.fixture
def invoice_world(world, settings):
    settings.OWN_COMPANY_ID = world["seller_co"].pk
    world["sender"] = _with_role(world, "invoice-sender@send.test", "finance.invoice")
    world["invoice"] = _invoice(world, "ISSUED", due_date=timezone.localdate())
    deal = world["invoice"].deal
    deal.manager = world["seller_user"]  # ведёт заявку не тот, кто отправляет
    deal.save(update_fields=["manager"])
    return world


@pytest.fixture(autouse=True)
def letters_run_at_once():
    """Очередь писем в тесте выполняется на месте: ссылка получателя и письмо выпускаются, как у воркера."""
    from crm.services.document_letters import deliver_document_letter

    with patch("crm.tasks.send_document_link_email.delay", side_effect=deliver_document_letter):
        yield


def _send(world, capture):
    invoice = world["invoice"]
    invoice.refresh_from_db()
    token = outbox.window("invoice", invoice)["token"]
    with capture(execute=True):
        _, error = send_invoice(invoice, world["sender"], token)
    assert error is None, error
    invoice.refresh_from_db()
    return invoice


def _logs(invoice) -> list[EmailLog]:
    links = DocumentLink.objects.filter(invoice=invoice).exclude(recipient_email="").order_by("pk")
    return [link.email_log for link in links]


def _event(inline_queue, short: str, log: EmailLog, invoice, **data):
    envelope = crm_event(short)
    envelope["data"] = {
        "requester": "erp",
        "request_key": f"erp:email_log:{log.pk}",
        "purpose": "document_link_sent",
        "ref": {"kind": "invoice", "id": str(invoice.pk)},
        "email_log_id": 1,
        **({"sent_at": envelope["time"]} if short == "mail.sent" else {"failed_at": envelope["time"]}),
        **data,
    }
    with inline_queue(execute=True):
        assert signed_post(envelope).status_code == 200
    return envelope


def _state(invoice):
    found = letter_state.of_document("invoice", invoice)
    return found if found is None else {"state": found["state"], "reason": found["reason"]}


def _bells():
    return list(Notification.objects.filter(event_code="invoice.email_failed").values_list("user_id", flat=True))


def test_a_letter_goes_queued_then_accepted_then_refused(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    assert _state(invoice_world["invoice"]) is None  # писем не было — строки нет
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    assert _state(invoice) == {"state": "queued", "reason": None}
    logs = _logs(invoice)
    for log in logs:
        _event(inline_queue, "mail.sent", log, invoice)
    assert _state(invoice) == {"state": "sent", "reason": None}

    # отчёт о недоставке после «принято»: адресат один, причина — на карточке; повтор той же доставки и повтор отчёта
    # CRM второй строки в колокольчике не дают
    envelope = _event(inline_queue, "mail.failed", logs[0], invoice, reason="mailbox_not_found")
    with inline_queue(execute=True):
        assert signed_post(envelope).status_code == 200
    _event(inline_queue, "mail.failed", logs[0], invoice, reason="mailbox_not_found")
    assert _state(invoice) == {"state": "failed", "reason": "mailbox_not_found"}
    assert _bells() == [invoice_world["sender"].pk]  # тому, кто отправил, а не ведущему заявку


def test_the_card_of_the_screen_carries_the_state(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    _event(inline_queue, "mail.failed", _logs(invoice)[0], invoice, reason="rejected")
    response = api(invoice_world["sender"]).get(f"/api/v1/finance/receivables/{invoice.pk}/")
    assert response.status_code == 200, response.content
    assert response.json()["mail"] == {
        "state": "failed",
        "reason": "refused",
        "queued_on": str(timezone.localdate()),
    }


def test_a_report_about_another_letter_does_not_change_this_one(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    (log, *_) = _logs(invoice)
    stranger = EmailLog.objects.create(template="x", subject="s", to_emails=["c@x.test"], status="QUEUED")
    _event(inline_queue, "mail.failed", stranger, invoice, reason="rejected", ref={"kind": "act", "id": "1"})
    _event(inline_queue, "mail.failed", log, invoice, reason="rejected", requester="eds")
    assert _state(invoice) == {"state": "queued", "reason": None}


def test_a_new_send_starts_again_and_the_old_refusal_is_not_shown(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    _event(inline_queue, "mail.failed", _logs(invoice)[0], invoice, reason="rejected")
    with patch(
        "crm.tasks.send_document_link_email.delay", side_effect=lambda *a: None
    ):  # задача ещё не выпустила ссылку
        invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    assert _state(invoice) == {"state": "queued", "reason": None}


def test_a_failed_handler_leaves_the_letter_as_it_was(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    log = _logs(invoice)[0]
    with patch("notifications.mail_failure.notify_sender", side_effect=RuntimeError("boom")):
        _event(inline_queue, "mail.failed", log, invoice, reason="rejected")
    log.refresh_from_db()
    assert log.status == EmailLog.STATUS_QUEUED and _bells() == []
    assert _state(invoice) == {"state": "queued", "reason": None}


def test_nobody_to_write_to_is_refused_before_the_action(invoice_world, django_capture_on_commit_callbacks):
    invoice = invoice_world["invoice"]  # без фикстуры `contacts` у компании нет людей
    window = outbox.window("invoice", invoice)
    assert window["reaches_nobody"] is True
    with django_capture_on_commit_callbacks(execute=True):
        _, error = send_invoice(invoice, invoice_world["sender"], window["token"])
    assert error == outbox.NO_RECIPIENTS
    assert not EmailLog.objects.exists() and _state(invoice) is None
