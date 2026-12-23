# flake8: noqa: F811  (fixtures are imported from sibling tests)
"""OUT-D: сообщение контрагенту не дошло — отправитель узнаёт об этом, а карточка называет получателя."""

from unittest.mock import patch

import pytest
from integration.tests import bus_support
from integration.tests.test_bus_wiring import crm_event, inline_queue, signed_post  # noqa: F401
from portal.models_doclink import DocumentLink
from portal.services import doc_delivery, doc_links

from crm.services import outbox
from crm.tests.test_outbox_act import _act, _send_from_window, _telegram_contact, act_world, outgoing  # noqa: F401
from crm.tests.test_post_contract_emails import contacts, lookups, world  # noqa: F401
from notifications.models import Notification

pytestmark = pytest.mark.django_db

FAILED = "uz.railtech.crm.document_link.delivery_failed.v1"


@pytest.fixture(autouse=True)
def deal_owner(act_world):
    """Отправитель документа — менеджер сделки: у сделки фикстуры его нет, а без него сообщать некому."""
    deal = act_world["invoice"].deal
    deal.manager = act_world["seller_user"]
    deal.save(update_fields=["manager"])


def _told(user, event_code: str) -> list[Notification]:
    return list(Notification.objects.filter(user=user, event_code=event_code, is_read=False))


def _sender(act_world):
    deal = _act(act_world).deal
    return deal.manager or deal.assigned_to


def _bot_link(act_world) -> DocumentLink:
    [event] = bus_support.published("document_link.telegram_requested")
    link = DocumentLink.objects.get(pk=event["data"]["payload"]["link_id"])
    assert link.recipient_email == ""
    return link


def _failed(link_id: int, reason: str, inline_queue):
    envelope = crm_event("document_link.delivery_failed")
    envelope["data"].update(link_id=link_id, reason=reason)
    with inline_queue(execute=True):
        assert signed_post(envelope).status_code == 200
    return envelope


def _card(act_world):
    act = _act(act_world)
    return doc_links.document_link_rows("act", act)


def _sent_to_bot(act_world, django_capture_on_commit_callbacks):
    contact = _telegram_contact(act_world)
    _send_from_window(act_world, django_capture_on_commit_callbacks)
    return contact, _bot_link(act_world)


def test_the_bot_refusal_reaches_the_sender_once_and_shows_on_the_card(
    act_world, outgoing, inline_queue, django_capture_on_commit_callbacks
):
    contact, link = _sent_to_bot(act_world, django_capture_on_commit_callbacks)

    envelope = _failed(link.pk, "no_linked_telegram", inline_queue)
    with inline_queue(execute=True):
        assert signed_post(envelope).status_code == 200  # повтор той же доставки
    _failed(link.pk, "no_linked_telegram", inline_queue)  # и повторное событие CRM о той же ссылке

    [told] = _told(_sender(act_world), "act.link_failed")
    assert _act(act_world).number in told.title
    assert told.message.startswith(f"{contact.name}: у получателя не подключён мессенджер.")
    [row] = _card(act_world)
    assert row["delivery_failure"] == "no_linked_telegram" and row["recipient_hint"] == contact.name


def test_sending_again_removes_the_mark_and_the_notice(
    act_world, outgoing, inline_queue, django_capture_on_commit_callbacks
):
    contact, link = _sent_to_bot(act_world, django_capture_on_commit_callbacks)
    _failed(link.pk, "bot_blocked", inline_queue)
    sender = _sender(act_world)
    token = outbox.window("act", _act(act_world))["token"]

    from crm.services import act_sending

    with django_capture_on_commit_callbacks(execute=True):
        _, error = act_sending.send_act(_act(act_world).pk, act_world["accountant"], token)

    assert error is None, error
    assert [row["delivery_failure"] for row in _card(act_world)] == [None, None]
    assert _told(sender, "act.link_failed") == []


def test_a_recipient_with_email_is_not_reported_when_the_bot_copy_fails(
    act_world, contacts, outgoing, inline_queue, django_capture_on_commit_callbacks
):
    _send_from_window(act_world, django_capture_on_commit_callbacks)
    link, _ = doc_links.mint_document_link("act", _act(act_world), "tg@buyer-g3.example", "Telegram Contact")

    _failed(link.pk, "bot_blocked", inline_queue)

    assert not Notification.objects.filter(event_code="act.link_failed").exists()
    link.refresh_from_db()
    assert link.delivery_failed_at is None


def test_a_request_the_bus_gave_up_on_is_reported(act_world, outgoing, django_capture_on_commit_callbacks):
    from rt_bus.django.models import Delivery, Outbox

    contact, link = _sent_to_bot(act_world, django_capture_on_commit_callbacks)
    event = Outbox.objects.get(envelope__data__payload__link_id=link.pk)
    Delivery.objects.update_or_create(
        event_id=event.pk,
        subscriber="crm",
        defaults={
            "event_type": event.type,
            "status": "dead",
            "attempts": 7,
            "created_at": event.created_at,
            "updated_at": event.created_at,
        },
    )

    assert doc_delivery.report_dead_deliveries() == 1
    assert doc_delivery.report_dead_deliveries() == 0

    [told] = _told(_sender(act_world), "act.link_failed")
    assert "после всех повторов" in told.message


@pytest.mark.parametrize("kind", ["act", "invoice"])
def test_a_letter_that_did_not_get_into_the_queue_is_reported(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks, kind
):
    from crm.services import invoice_lifecycle

    letter, _ = outgoing
    letter.delay.side_effect = ConnectionError("broker is down")
    if kind == "act":
        _send_from_window(act_world, django_capture_on_commit_callbacks)
        document = _act(act_world)
    else:
        document = act_world["invoice"]
        window = outbox.window("invoice", document)
        with django_capture_on_commit_callbacks(execute=True):
            _, error = invoice_lifecycle.send_invoice(document, act_world["seller_user"], window["token"])
        assert error is None, error
    sender = document.deal.manager or document.deal.assigned_to

    told = _told(sender, f"{kind}.email_failed")

    assert told and all("письмо не поставлено в очередь отправки" in row.message for row in told)
    rows = doc_links.document_link_rows(kind, document)
    assert rows and {row["delivery_failure"] for row in rows} == {"queue_unavailable"}
    assert {row["state"] for row in rows} == {"revoked"}  # ссылка, которой нет у получателя, не живёт


def test_a_mail_bounce_marks_the_recipient_on_the_card(act_world, contacts, outgoing):
    from notifications import mail_bus

    act_world["invoice"].deal.refresh_from_db()
    link, _ = doc_links.mint_document_link("invoice", act_world["invoice"], "plain@buyer-g3.example", "Plain")

    mail_bus._tell_sender(
        {"ref": {"kind": "invoice", "id": str(act_world["invoice"].pk)}, "reason": "mailbox_not_found"},
        type("Log", (), {"to_emails": ["plain@buyer-g3.example"]})(),
    )

    link.refresh_from_db()
    assert link.delivery_failure == "mailbox_not_found"


def test_the_contract_window_names_a_contact_with_telegram_only(act_world, outgoing):
    from sales.models import Contract

    contact = _telegram_contact(act_world)
    contract = Contract.objects.filter(deal=act_world["invoice"].deal).first() or Contract.objects.create(
        deal=act_world["invoice"].deal, number="Д-OUT-D"
    )

    window = outbox.window("contract", contract)

    assert [(p["name"], p["channels"]) for p in window["recipients"]] == [(contact.name, ["telegram"])]
    assert not window["attachment_pdf"] and not window["reaches_nobody"]


def test_the_contract_link_goes_to_a_telegram_only_contact(act_world, outgoing):
    from sales.models import Contract

    from crm.services.document_letters import email_document

    _telegram_contact(act_world)
    contract = Contract.objects.filter(deal=act_world["invoice"].deal).first() or Contract.objects.create(
        deal=act_world["invoice"].deal, number="Д-OUT-D"
    )
    with patch("integration.services.events.publish_document_link_telegram", return_value=object()) as publish:
        with outbox.permit("contract", contract.pk):
            assert email_document("contract", contract) == 0

    assert publish.call_args.kwargs["document_kind"] == "contract" and publish.call_args.kwargs["link_id"]


def test_a_letter_the_mail_service_did_not_take_is_reported(
    act_world, contacts, outgoing, django_capture_on_commit_callbacks
):
    from notifications.models import EmailLog

    from crm.services.document_letters import deliver_document_letter

    _send_from_window(act_world, django_capture_on_commit_callbacks)
    act = _act(act_world)
    refused = type("Log", (), {"status": EmailLog.STATUS_FAILED})()
    with patch("notifications.emails.send_templated_email", return_value=refused):
        result = deliver_document_letter("act", act.pk, "plain@buyer-g3.example", "Plain")

    assert result["status"] == "failed"
    [row] = doc_links.document_link_rows("act", act)
    assert row["delivery_failure"] == "mail_not_accepted"
    [told] = _told(act_world["seller_user"], "act.email_failed")
    assert "почтовый сервис не принял письмо" in told.message
