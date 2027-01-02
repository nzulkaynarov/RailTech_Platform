# flake8: noqa: F811  (fixtures are imported from sibling tests)
"""OUT-D: сообщение контрагенту не дошло — отправитель узнаёт об этом, а карточка называет получателя."""

from unittest.mock import patch

import pytest
from integration.tests import bus_support
from integration.tests.test_bus_wiring import crm_event, inline_queue, signed_post  # noqa: F401
from portal.models_doclink import DocumentLink
from portal.services import doc_delivery, doc_links

import core.storage
from crm.models import Act
from crm.services import outbox
from crm.services.billing import generate_act
from crm.tests.projects_world import api
from crm.tests.test_action_notification_recipients import _with_role
from crm.tests.test_outbox_act import _act, _send_from_window, _telegram_contact, act_world, outgoing  # noqa: F401
from crm.tests.test_post_contract_emails import contacts, lookups, world  # noqa: F401
from notifications.models import Notification
from notifications.tests.test_mail_bus import BUS_BACKEND, PAIR_SECRET, _FakeTempStorage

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
    # SEND-TRUE-2: отказ — тому, кто нажал «Отправить», а не ведущему заявку
    sender = act_world["accountant"] if kind == "act" else act_world["seller_user"]

    told = _told(sender, f"{kind}.email_failed")

    assert told and all("письмо не поставлено в очередь отправки" in row.message for row in told)
    rows = doc_links.document_link_rows(kind, document)
    assert rows and {row["delivery_failure"] for row in rows} == {"queue_unavailable"}
    assert {row["state"] for row in rows} == {"revoked"}  # ссылка, которой нет у получателя, не живёт


def _send_letter(act_world, email: str, name: str):
    """Письмо с актом получателю настоящей задачей; `(ссылка этого письма, его запись в журнале писем)`."""
    from crm.services.document_letters import deliver_document_letter

    act = _act(act_world)
    assert deliver_document_letter("act", act.pk, email, name)["status"] == "sent"
    link = DocumentLink.objects.filter(act=act, recipient_email=email).order_by("-pk").first()
    assert link.email_log is not None
    return link, link.email_log


def _mail(event: str, log, **data) -> None:
    from notifications import mail_bus

    act_id = DocumentLink.objects.filter(email_log=log).values_list("act_id", flat=True).get()
    ref = {"kind": "act", "id": str(act_id)}
    mail_bus.apply_mail_result(
        event, {"requester": "erp", "request_key": f"erp:email_log:{log.pk}", "ref": ref, **data}
    )


@pytest.fixture
def two_letters(act_world, contacts, outgoing, django_capture_on_commit_callbacks):
    """Два письма по акту одному адресу и одно — второму получателю."""
    _send_from_window(act_world, django_capture_on_commit_callbacks)
    first = _send_letter(act_world, "plain@buyer-g3.example", "Plain Contact")
    second = _send_letter(act_world, "plain@buyer-g3.example", "Plain Contact")
    other = _send_letter(act_world, "tg@buyer-g3.example", "Telegram Contact")
    return first, second, other


def test_a_late_bounce_of_the_first_letter_does_not_mark_the_second(act_world, two_letters):
    from notifications import mail_bus

    (first, first_log), (second, _), _other = two_letters

    _mail(mail_bus.MAIL_FAILED, first_log, reason="mailbox_full")

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.delivery_failure == "mailbox_full" and second.delivery_failed_at is None
    assert not doc_delivery.has_undelivered("act", _act(act_world))


def test_success_of_one_recipient_keeps_the_notice_about_another(act_world, two_letters):
    from notifications import mail_bus

    _first, (_second, log), (_other, other_log) = two_letters
    _mail(mail_bus.MAIL_FAILED, log, reason="mailbox_not_found")
    _mail(mail_bus.MAIL_FAILED, other_log, reason="mailbox_full")

    _send_letter(act_world, "tg@buyer-g3.example", "Telegram Contact")
    _, sent_log = _send_letter(act_world, "tg@buyer-g3.example", "Telegram Contact")
    _mail(mail_bus.MAIL_SENT, sent_log)

    [left] = _told(act_world["seller_user"], "act.email_failed")
    assert left.event_params["to"] == "plain@buyer-g3.example"
    assert doc_delivery.has_undelivered("act", _act(act_world))


@pytest.fixture
def bus_mail(settings, monkeypatch):
    """Письма уходят запросом по шине, как в стенде."""
    settings.EMAIL_BACKEND = BUS_BACKEND
    monkeypatch.setenv("RT_BUS_SECRET_ERP_CRM", PAIR_SECRET)
    monkeypatch.setattr(core.storage, "get_temp_storage", lambda: _FakeTempStorage())


def test_a_letter_the_bus_gave_up_on_is_reported(act_world, bus_mail, two_letters):
    from rt_bus.django.models import Delivery, Outbox

    from notifications.mail_bus import MAIL_REQUESTED

    _first, (link, log), _other = two_letters
    event = Outbox.objects.get(type=MAIL_REQUESTED, envelope__data__request_key=f"erp:email_log:{log.pk}")
    _give_up(Delivery, event)

    assert doc_delivery.report_dead_deliveries() == 1
    assert doc_delivery.report_dead_deliveries() == 0

    link.refresh_from_db()
    assert link.delivery_failure == "mail_not_accepted"
    assert len(_told(act_world["seller_user"], "act.email_failed")) == 1


def _give_up(deliveries, event) -> None:
    deliveries.objects.update_or_create(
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


def test_a_failed_notice_leaves_the_dead_request_for_the_next_pass(
    act_world, outgoing, django_capture_on_commit_callbacks
):
    from rt_bus.django.models import Delivery, Outbox

    contact, link = _sent_to_bot(act_world, django_capture_on_commit_callbacks)
    _give_up(Delivery, Outbox.objects.get(envelope__data__payload__link_id=link.pk))

    with patch("notifications.mail_failure.notify_sender", side_effect=RuntimeError("no database")):
        assert doc_delivery.report_dead_deliveries() == 0
    link.refresh_from_db()
    assert link.delivery_failed_at is None

    assert doc_delivery.report_dead_deliveries() == 1
    assert len(_told(_sender(act_world), "act.link_failed")) == 1


def test_a_late_bot_refusal_about_the_old_link_is_not_reported(
    act_world, outgoing, inline_queue, django_capture_on_commit_callbacks
):
    from crm.services import act_sending

    _contact, old = _sent_to_bot(act_world, django_capture_on_commit_callbacks)
    token = outbox.window("act", _act(act_world))["token"]
    with django_capture_on_commit_callbacks(execute=True):
        act_sending.send_act(_act(act_world).pk, act_world["accountant"], token)

    _failed(old.pk, "bot_blocked", inline_queue)

    assert _told(_sender(act_world), "act.link_failed") == []
    assert [row["delivery_failure"] for row in _card(act_world)] == [None, None]
    assert not doc_delivery.has_undelivered("act", _act(act_world))


def test_the_previous_code_can_still_create_a_link(act_world, contacts):
    """Между migrate и up и после отката прежний код вставляет строку без новых колонок."""
    from django.db import connection

    link, _ = doc_links.mint_document_link("act", _act_or_release(act_world), "plain@buyer-g3.example", "Plain")
    new = {"id", "token_hash", "delivery_failed_at", "delivery_failure", "email_log_id"}
    columns = [f.column for f in DocumentLink._meta.local_fields if f.column not in new]
    listed = ", ".join(f'"{c}"' for c in columns)
    table = DocumentLink._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table} (token_hash, {listed}) SELECT %s, {listed} FROM {table} WHERE id = %s",
            ["0" * 64, link.pk],
        )

    old = DocumentLink.objects.get(token_hash="0" * 64)
    assert old.delivery_failure == "" and old.delivery_failed_at is None and old.email_log_id is None


def _act_or_release(act_world) -> Act:
    act, error = generate_act(act_world["invoice"].id, actor=act_world["accountant"])
    assert error is None, error
    return act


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
    from crm.services.document_letters import deliver_document_letter
    from notifications.models import EmailLog

    _send_from_window(act_world, django_capture_on_commit_callbacks)
    act = _act(act_world)
    refused = type("Log", (), {"status": EmailLog.STATUS_FAILED, "pk": None})()
    with patch("notifications.emails.send_templated_email", return_value=refused):
        result = deliver_document_letter("act", act.pk, "plain@buyer-g3.example", "Plain")

    assert result["status"] == "failed"
    [row] = doc_links.document_link_rows("act", act)
    assert row["delivery_failure"] == "mail_not_accepted"
    [told] = _told(act_world["seller_user"], "act.email_failed")
    assert "почтовый сервис не принял письмо" in told.message


def test_a_contract_waiting_for_the_client_is_sent_again_without_a_status_change(
    act_world, outgoing, django_capture_on_commit_callbacks
):
    from sales.models import Contract, ContractStatus

    from crm.services import contract_flow

    _telegram_contact(act_world)
    deal = act_world["invoice"].deal
    contract = Contract.objects.filter(deal=deal).first() or Contract.objects.create(deal=deal, number="Д-OUT-D")
    contract.status = ContractStatus.objects.get(code="PENDING_CLIENT")
    contract.save(update_fields=["status"])
    actor = _with_role(act_world, "contract-manager@out.test", "contract.manage")
    assert contract_flow.can_resend(contract, actor)
    stale = outbox.window("contract", contract)["token"]
    contract.save(update_fields=["updated_at"])

    _, error = contract_flow.apply_transition(contract.pk, "send_to_client", actor, send_token=stale)
    assert error == outbox.WINDOW_STALE
    response = api(actor).get(f"/api/v1/crm/contracts/{contract.pk}/send-window/")
    assert response.status_code == 200, response.content
    token = response.json()["token"]
    with patch("integration.services.events.publish_document_link_telegram", return_value=object()) as publish:
        with django_capture_on_commit_callbacks(execute=True):
            _, error = contract_flow.apply_transition(contract.pk, "send_to_client", actor, send_token=token)

    assert error is None, error
    assert publish.call_args.kwargs["document_kind"] == "contract"
    _, error = contract_flow.apply_transition(contract.pk, "send_to_client", actor, send_token=token)
    assert error == outbox.WINDOW_STALE  # та же подпись окна второй раз письма не даёт
    contract.refresh_from_db()
    assert contract.status.code == "PENDING_CLIENT"
