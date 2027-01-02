# flake8: noqa: F811  (fixtures are imported from sibling tests)
"""SEND-TRUE-2: на объекте — только письма последней отправки; потерянное письмо не выдаётся за прежнее."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from integration.tests.test_bus_wiring import crm_event, inline_queue, signed_post  # noqa: F401
from parties.models import Contact
from portal.models_doclink import DocumentLink
from portal.services import doc_delivery, letter_state

from core.models import EmailLog
from crm.models import ActivityLog, ActStatus
from crm.services import outbox
from crm.services.billing import reissue_act
from crm.services.invoice_lifecycle import send_invoice
from crm.tasks import send_document_link_email
from crm.tests.projects_world import api
from crm.tests.test_action_notification_recipients import _with_role
from crm.tests.test_outbox_delivery import _act, _send_from_window, _send_letter, act_world, outgoing  # noqa: F401
from crm.tests.test_post_contract_emails import contacts, lookups, world  # noqa: F401
from crm.tests.test_send_true2 import (  # noqa: F401
    _bells,
    _event,
    _logs,
    _send,
    _state,
    invoice_world,
    letters_run_at_once,
)
from notifications.models import Notification

pytestmark = pytest.mark.django_db


def _bare(state) -> tuple | None:
    return None if state is None else (state["state"], state["reason"])


def test_a_replaced_contact_ends_the_old_refusal(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    for log in _logs(invoice):
        _event(inline_queue, "mail.failed", log, invoice, reason="mailbox_not_found")
    assert _bare(_state(invoice)) == ("failed", "mailbox_not_found")

    company = invoice.deal.company
    Contact.objects.filter(company=company).update(archived_at=timezone.now())
    person = Contact.objects.create(company=company, name="New Person", email="New@buyer-g3.example", is_primary=True)
    invoice.deal.contact = person
    invoice.deal.save(update_fields=["contact"])
    seen = DocumentLink.objects.filter(invoice=invoice).count()
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    for link in DocumentLink.objects.filter(invoice=invoice).order_by("pk")[seen:]:
        _event(inline_queue, "mail.sent", link.email_log, invoice)

    assert letter_state.of_document("invoice", invoice) == {
        "state": "sent",
        "reason": None,
        "queued_on": timezone.localdate(),
    }


def _lose(*args):
    """Задача письма, у которой не собирается PDF: все повторы кончаются ничем."""
    with patch("crm.services.document_letters.deliver_document_letter", side_effect=RuntimeError("render")):
        send_document_link_email.apply(args=args, retries=send_document_link_email.max_retries)


def test_a_letter_task_that_gave_up_is_a_refusal_and_a_notice(
    invoice_world, contacts, django_capture_on_commit_callbacks
):
    with patch("crm.tasks.send_document_link_email.delay", side_effect=_lose):
        invoice = _send(invoice_world, django_capture_on_commit_callbacks)

    assert _bare(_state(invoice)) == ("failed", "other")
    assert set(_bells()) == {invoice_world["sender"].pk}


def test_a_repeat_that_was_lost_does_not_show_the_previous_letter(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    for log in _logs(invoice):
        _event(inline_queue, "mail.sent", log, invoice)
    with patch("crm.tasks.send_document_link_email.delay"):  # задача потерялась совсем
        invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    assert _bare(_state(invoice)) == ("queued", None)

    ActivityLog.objects.filter(event_code=letter_state.SEND_CODE).update(
        timestamp=timezone.now() - letter_state.QUEUE_WAIT - timedelta(minutes=1)
    )
    DocumentLink.objects.filter(invoice=invoice).update(created_at=timezone.now() - timedelta(days=1))
    assert _bare(_state(invoice)) == ("failed", "other")


def test_the_mark_on_the_link_counts_even_when_the_mail_journal_still_waits(
    invoice_world, contacts, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    link = DocumentLink.objects.filter(invoice=invoice).exclude(email_log=None).first()
    assert link.email_log.status == EmailLog.STATUS_QUEUED

    assert doc_delivery.mark(link.pk, doc_delivery.NOT_ACCEPTED)

    assert _bare(_state(invoice)) == ("failed", "other")


def test_the_history_says_queued_and_then_that_it_did_not_arrive(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    rows = lambda: list(  # noqa: E731
        ActivityLog.objects.filter(deal=invoice.deal, event_code__startswith="project.client_message")
        .order_by("pk")
        .values_list("action", flat=True)
    )
    assert rows() and all(row.startswith("Клиенту поставлено в отправку письмо «") for row in rows())
    queued = len(rows())

    log = _logs(invoice)[0]
    _event(inline_queue, "mail.failed", log, invoice, reason="rejected")
    _event(inline_queue, "mail.failed", log, invoice, reason="rejected")

    [refused] = rows()[queued:]
    assert refused == f"Клиенту не дошло письмо по документу {invoice.number} — {log.to_emails[0]}"


@pytest.mark.parametrize("reads_invoices", [True, False])
def test_the_notice_opens_what_its_reader_can_open(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks, reads_invoices
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    with patch(
        "crm.services.deal_emails._invoice_readers",
        side_effect=lambda ids: set(ids) if reads_invoices else set(),
    ):
        _event(inline_queue, "mail.failed", _logs(invoice)[0], invoice, reason="rejected")

    [row] = Notification.objects.filter(event_code="invoice.email_failed")
    if reads_invoices:
        assert row.link == f"/eds/payments/{invoice.pk}?panel=open"
    else:
        assert row.link.startswith("/eds/projects/")


def test_a_disabled_sender_is_replaced_by_one_responsible_person(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)
    sender = invoice_world["sender"]
    sender.is_active = False
    sender.save(update_fields=["is_active"])

    _event(inline_queue, "mail.failed", _logs(invoice)[0], invoice, reason="rejected")

    assert _bells() == [invoice_world["seller_user"].pk]


def test_the_raw_answer_of_a_mail_server_stays_out_of_the_notice(
    invoice_world, contacts, inline_queue, django_capture_on_commit_callbacks
):
    invoice = _send(invoice_world, django_capture_on_commit_callbacks)

    _event(
        inline_queue,
        "mail.failed",
        _logs(invoice)[0],
        invoice,
        reason="something_new",
        detail="550 5.7.1 mx1.internal.example refused",
    )

    [row] = Notification.objects.filter(event_code="invoice.email_failed")
    assert "internal" not in row.message + str(row.event_params)
    assert "отправить не удалось" in row.message


def test_the_act_card_follows_the_letter_and_forgets_the_returned_edition(
    act_world, contacts, outgoing, inline_queue, django_capture_on_commit_callbacks
):
    from notifications import mail_bus

    def card():
        act = _act(act_world)
        response = api(act_world["accountant"]).get(f"/api/v1/crm/projects/{act.deal_id}/")
        assert response.status_code == 200, response.content
        return response.json()["act"]["mail"]

    _send_from_window(act_world, django_capture_on_commit_callbacks)
    _link, log = _send_letter(act_world, "plain@buyer-g3.example", "Plain Contact")
    assert card()["state"] == "queued"
    log.status = EmailLog.STATUS_SENT
    log.save(update_fields=["status"])

    mail_bus.apply_mail_result(
        mail_bus.MAIL_FAILED,
        {
            "requester": "erp",
            "request_key": f"erp:email_log:{log.pk}",
            "ref": {"kind": "act", "id": str(_act(act_world).pk)},
            "reason": "rejected",
        },
    )
    assert _bare(card()) == ("failed", "refused")

    act = _act(act_world)
    act.status = ActStatus.objects.get(code="DRAFT")
    act.rejection_reason = "x"
    act.save()
    fresh, error = reissue_act(act.pk, act_world["accountant"])
    assert error is None and fresh.sent_to_client_at is None

    assert letter_state.of_document("act", fresh) is None
