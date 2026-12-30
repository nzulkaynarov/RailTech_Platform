# flake8: noqa: F811  (fixtures `world`/`lookups`/`pw` are imported from sibling tests)
"""OUTBOX: счёт и договор уходят контрагенту только через подтверждённое окно «Отправка» (DECISIONS 2026-12-15 п. 3)."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from integration.models import CrmUserMapping
from portal.tests.conftest import join_own_company

from crm.constants import ContractStatusCode as S
from crm.services import outbox
from crm.services.invoice_lifecycle import issue_invoice, send_invoice
from crm.tests.projects_world import api, collect_visas, contract_in, pw, send_token  # noqa: F401
from crm.tests.test_post_contract_emails import _invoice, contacts, lookups, world  # noqa: F401

SEND = "/api/v1/crm/contracts/{id}/send-to-client/"
WINDOW = "/api/v1/crm/contracts/{id}/send-window/"


def _letters(mock):
    return [(call.args[0], call.args[2]) for call in mock.delay.call_args_list]


# ── договор ────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_contract_window_shows_who_how_from_whom(pw):
    contract = contract_in(pw, S.DRAFT)
    pw.deal.manager = pw.manager
    pw.deal.save(update_fields=["manager"])
    response = api(pw.accountant).get(WINDOW.format(id=contract.id))
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "contract" and body["token"] and body["attachment_pdf"] is True
    assert body["from_name"]
    assert body["reply_to"] == [pw.manager.email]
    assert body["reply_to_company_mailbox"] is True and body["language"] in {"ru", "uz", "en"}


def test_contract_window_names_who_signs_the_letter(pw):
    """SIG-3: the window carries the CRM id of the person the letter is signed by, so the screen can
    show the very signature that will go out; without a mapping the company signs."""
    contract = contract_in(pw, S.DRAFT)
    pw.deal.manager = pw.manager
    pw.deal.save(update_fields=["manager"])
    CrmUserMapping.objects.filter(user=pw.manager).delete()
    bare = api(pw.accountant).get(WINDOW.format(id=contract.id)).json()
    assert bare["signature_executor_id"] is None
    CrmUserMapping.objects.create(crm_user_id=4101, user=pw.manager)
    body = api(pw.accountant).get(WINDOW.format(id=contract.id)).json()
    assert body["signature_executor_id"] == 4101


def test_contract_cannot_be_sent_without_the_window(pw):
    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)
    with patch("crm.tasks.send_document_link_email") as letter:
        response = api(pw.accountant).post(SEND.format(id=contract.id), {}, format="json")
    assert response.status_code == 409 and response.json()["detail"] == "SEND_CONFIRMATION_REQUIRED"
    contract.refresh_from_db()
    assert contract.status.code == S.DRAFT
    letter.delay.assert_not_called()


def test_contract_window_that_went_stale_is_refused(pw):
    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)
    response = api(pw.accountant).post(SEND.format(id=contract.id), {"send_token": "0" * 40}, format="json")
    assert response.status_code == 409 and response.json()["detail"] == "SEND_WINDOW_STALE"
    contract.refresh_from_db()
    assert contract.status.code == S.DRAFT


def test_contract_goes_after_the_window_is_confirmed(pw, django_capture_on_commit_callbacks):
    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)
    with patch("crm.tasks.send_document_link_email"):
        with django_capture_on_commit_callbacks(execute=True):
            response = api(pw.accountant).post(
                SEND.format(id=contract.id), {"send_token": send_token(contract)}, format="json"
            )
    assert response.status_code == 200
    contract.refresh_from_db()
    assert contract.status.code == S.PENDING_CLIENT


def test_automatic_paths_never_send_a_contract(pw, django_capture_on_commit_callbacks):
    from crm.services import contract_flow
    from crm.services.contract_templates import try_auto_send

    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)
    assert try_auto_send(contract) is False
    assert contract_flow.apply_transition(contract.id, "send_to_client", None) == (None, outbox.CONFIRMATION_REQUIRED)
    # служебный вызов с токеном, но без человека, тоже не отправляет
    assert contract_flow.apply_transition(contract.id, "send_to_client", None, send_token=send_token(contract)) == (
        None,
        outbox.CONFIRMATION_REQUIRED,
    )
    contract.refresh_from_db()
    assert contract.status.code == S.DRAFT


def test_letter_without_permit_does_not_leave(pw, django_capture_on_commit_callbacks):
    from crm.services.document_letters import email_document

    contract = contract_in(pw, S.DRAFT)
    with patch("crm.tasks.send_document_link_email") as letter:
        with django_capture_on_commit_callbacks(execute=True):
            assert email_document("contract", contract) == 0
    letter.delay.assert_not_called()


# ── счёт ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_issuing_an_invoice_sends_nothing(world, contacts, django_capture_on_commit_callbacks):
    invoice = _invoice(world, "DRAFT")
    with patch("crm.tasks.send_document_link_email") as letter, patch("portal.tasks.send_notice_email") as notice:
        with django_capture_on_commit_callbacks(execute=True):
            issued, error = issue_invoice(invoice, world["seller_user"])
    assert error is None
    letter.delay.assert_not_called()
    notice.delay.assert_not_called()


def test_invoice_is_sent_only_with_the_confirmed_window(world, contacts, django_capture_on_commit_callbacks):
    invoice = _invoice(world, "ISSUED")
    seller = world["seller_user"]
    with patch("crm.tasks.send_document_link_email") as letter:
        with django_capture_on_commit_callbacks(execute=True):
            assert send_invoice(invoice, seller, None) == (None, outbox.CONFIRMATION_REQUIRED)
            assert send_invoice(invoice, seller, "bad") == (None, outbox.WINDOW_STALE)
        letter.delay.assert_not_called()
        window = outbox.window("invoice", invoice)
        assert window["recipients"] and window["attachment_pdf"] and window["token"]
        with django_capture_on_commit_callbacks(execute=True):
            sent, error = send_invoice(invoice, seller, window["token"])
    assert error is None and sent is not None
    shown = {r["address"] for r in window["recipients"]}
    sent_to = {address for _, address in _letters(letter)}
    assert sent_to and sent_to <= shown and {kind for kind, _ in _letters(letter)} == {"invoice"}


@pytest.mark.parametrize("kind", ["invoice", "contract", "act"])
def test_the_window_marks_exactly_who_gets_the_signed_letter(
    world, contacts, django_capture_on_commit_callbacks, kind
):
    """SIG-3: only the document letter carries a signature. A contact invited to the Cabinet is listed
    too but gets a Cabinet notice without it, so the window must not mark that person."""
    from parties.models import Contact

    from crm.models import Act
    from crm.services.document_letters import email_document

    Contact.objects.create(
        company=world["buyer_co"],
        name="Invited Colleague",
        email="colleague@buyer-g3.example",
        can_act=True,
        invited_at=timezone.now(),
    )
    if kind == "invoice":
        doc = _invoice(world, "ISSUED")
    elif kind == "contract":
        doc = world["contract"]
    else:
        doc = Act.objects.create(deal=world["deal"], contract=world["contract"], number="ACT-G3-1")
    window = outbox.window(kind, doc)
    listed = {r["address"].lower() for r in window["recipients"] if "email" in r["channels"]}
    marked = {r["address"].lower() for r in window["recipients"] if r["document_letter"]}
    with patch("crm.tasks.send_document_link_email") as letter, outbox.permit(kind, doc.pk):
        with django_capture_on_commit_callbacks(execute=True):
            email_document(kind, doc)
    sent_to = {address.lower() for _, address in _letters(letter)}
    assert marked == sent_to == {"plain@buyer-g3.example"}
    if kind != "contract":
        assert "colleague@buyer-g3.example" in listed - marked


def test_a_draft_invoice_cannot_be_sent(world, contacts):
    invoice = _invoice(world, "DRAFT")
    token = outbox.window("invoice", invoice)["token"]
    assert send_invoice(invoice, world["seller_user"], token) == (None, outbox.NOT_SENDABLE)


def test_invoice_issue_with_a_token_issues_and_sends(world, contacts, django_capture_on_commit_callbacks):
    from crm.tests.test_action_notification_recipients import _with_role

    accountant = _with_role(world, "accountant@g3.test", "finance.invoice")
    invoice = _invoice(world, "DRAFT")
    token = outbox.window("invoice", invoice)["token"]
    with patch("crm.tasks.send_document_link_email") as letter:
        with django_capture_on_commit_callbacks(execute=True):
            response = api(accountant).post(
                f"/api/v1/crm/invoices/{invoice.pk}/issue/", {"send_token": token}, format="json"
            )
    assert response.status_code == 200, response.content
    assert letter.delay.called
    stale = _invoice(world, "DRAFT")
    refused = api(accountant).post(f"/api/v1/crm/invoices/{stale.pk}/issue/", {"send_token": "bad"}, format="json")
    assert refused.status_code == 409
    stale.refresh_from_db()
    assert stale.status_code == "DRAFT"


def test_reply_to_is_the_manager_and_nothing_for_a_manager_without_mail(world, contacts):
    from accounts.models import CustomUser

    invoice = _invoice(world, "ISSUED")
    person = CustomUser.objects.create_user(email="mgr@own.example", username="mgr", password="x")
    join_own_company(person, world["seller_co"])
    world["deal"].manager = person
    world["deal"].save(update_fields=["manager"])
    invoice.deal.refresh_from_db()
    assert outbox.window("invoice", invoice)["reply_to"] == ["mgr@own.example"]
    person.email = ""
    person.save(update_fields=["email"])
    invoice.deal.refresh_from_db()
    window = outbox.window("invoice", invoice)
    assert window["reply_to"] == [] and window["reply_to_company_mailbox"] is True


def test_invoice_window_names_no_channel_that_does_not_send(world, contacts):
    """Бот по событию выставления молчит, а ссылка в мессенджер уходит только по своему правилу: окно не называет бота,
    пока ни одно из двух его не шлёт."""
    invoice = _invoice(world, "ISSUED")
    with (
        patch("portal.services.doc_links.letter_goes_to_messenger", return_value=False),
        patch("portal.services.notices.crm_bot_reaches", return_value=True),
    ):
        window = outbox.window("invoice", invoice)
    named = {channel for person in window["recipients"] for channel in person["channels"]}
    assert named and "telegram" not in named and "telegram_if_connected" not in named


# ── подпись окна привязана к тому, что показано ────────────────────────────────────────────────────────────────────


def _addresses(invoice):
    return {r["address"] for r in outbox.window("invoice", invoice)["recipients"]}


def test_token_stale_when_the_recipient_changes(world, contacts):
    from parties.models import Contact

    invoice = _invoice(world, "ISSUED")
    token = outbox.window("invoice", invoice)["token"]
    before = _addresses(invoice)
    Contact.objects.filter(email="plain@buyer-g3.example").update(email="other@buyer-g3.example")
    invoice.deal.refresh_from_db()
    assert _addresses(invoice) != before
    assert outbox.confirmed("invoice", invoice, token) == outbox.WINDOW_STALE


def test_token_of_one_invoice_does_not_send_another(world, contacts):
    token = outbox.window("invoice", _invoice(world, "ISSUED"))["token"]
    assert outbox.confirmed("invoice", _invoice(world, "ISSUED"), token) == outbox.WINDOW_STALE


def test_token_of_invoice_kind_does_not_confirm_a_contract(world, contacts):
    token = outbox.window("invoice", _invoice(world, "ISSUED"))["token"]
    assert outbox.confirmed("contract", world["contract"], token) == outbox.WINDOW_STALE


def test_token_stale_when_the_invoice_is_edited_after_the_window(world, contacts):
    from datetime import date
    from decimal import Decimal

    invoice = _invoice(world, "DRAFT")
    token = outbox.window("invoice", invoice)["token"]
    invoice.due_date = date(2031, 1, 1)
    invoice.total_incl_vat = Decimal("999")
    invoice.save()
    assert outbox.confirmed("invoice", invoice, token) == outbox.WINDOW_STALE


def test_token_stale_when_the_contract_is_redrawn_after_the_window(world, contacts):
    contract = world["contract"]
    token = outbox.window("contract", contract)["token"]
    contract.frozen_template_body = "redrawn after the approved deviation"
    contract.save()
    assert outbox.confirmed("contract", contract, token) == outbox.WINDOW_STALE


def test_token_stale_when_the_sender_changes(world, contacts):
    from accounts.models import CustomUser

    invoice = _invoice(world, "ISSUED")
    one = CustomUser.objects.create_user(email="one@own.example", username="one", password="x")
    join_own_company(one, world["seller_co"])
    world["deal"].manager = one
    world["deal"].save(update_fields=["manager"])
    invoice.deal.refresh_from_db()
    token = outbox.window("invoice", invoice)["token"]
    two = CustomUser.objects.create_user(email="two@own.example", username="two", password="x")
    join_own_company(two, world["seller_co"])
    world["deal"].manager = two
    world["deal"].save(update_fields=["manager"])
    invoice.deal.refresh_from_db()
    assert outbox.window("invoice", invoice)["reply_to"] == ["two@own.example"]
    assert outbox.confirmed("invoice", invoice, token) == outbox.WINDOW_STALE


def test_token_stale_when_the_language_changes(world, contacts):
    from parties.models import Contact

    invoice = _invoice(world, "ISSUED")
    shown = outbox.window("invoice", invoice)
    Contact.objects.filter(email="plain@buyer-g3.example").update(language="uz" if shown["language"] != "uz" else "ru")
    invoice.deal.refresh_from_db()
    assert outbox.window("invoice", invoice)["language"] != shown["language"]
    assert outbox.confirmed("invoice", invoice, shown["token"]) == outbox.WINDOW_STALE


# ── клиент видит счёт только после окна ────────────────────────────────────────────────────────────────────────────


def _in_cabinet(world, invoice) -> bool:
    from portal.projections import client_invoices_q

    from crm.models import Invoice

    return Invoice.objects.filter(client_invoices_q(), deal__company=world["buyer_co"], pk=invoice.pk).exists()


def test_issued_without_the_window_is_not_in_the_cabinet(world, contacts):
    invoice = _invoice(world, "DRAFT")
    issued, error = issue_invoice(invoice, world["seller_user"])
    assert error is None and issued.sent_to_client_at is None
    assert not _in_cabinet(world, issued)


def test_sent_through_the_window_is_in_the_cabinet(world, contacts, django_capture_on_commit_callbacks):
    invoice = _invoice(world, "DRAFT")
    issued, _ = issue_invoice(invoice, world["seller_user"])
    token = outbox.window("invoice", issued)["token"]
    with django_capture_on_commit_callbacks(execute=True):
        sent, error = send_invoice(issued, world["seller_user"], token)
    assert error is None and sent.sent_to_client_at is not None
    assert _in_cabinet(world, sent)


def test_unsent_invoice_is_not_in_the_bot_summary_and_not_reminded(world, contacts):
    from integration.services.summary import _receivable_totals

    invoice = _invoice(world, "ISSUED")
    assert _receivable_totals(world["buyer_co"])
    invoice.sent_to_client_at = None
    invoice.save(update_fields=["sent_to_client_at"])
    assert not _receivable_totals(world["buyer_co"])
    from portal.projections import client_invoices_visible

    assert not client_invoices_visible(invoice)


def test_without_the_right_the_refusal_is_about_rights_not_about_the_window(pw):
    """Право проверяется раньше токена окна: без права и без токена отказ — 403 по правам (с «кто может»), а не 409 окна."""
    contract = contract_in(pw, S.DRAFT)
    collect_visas(contract)
    response = api(pw.outsider).post(SEND.format(id=contract.id), {}, format="json")
    assert response.status_code == 403
    assert response.json()["detail"] != "SEND_CONFIRMATION_REQUIRED"
    contract.refresh_from_db()
    assert contract.status.code == S.DRAFT


# ── «отправлен ли и когда» (OUT-B-2) ───────────────────────────────────────────────────────────────────────────────


def _unsent(world):
    invoice = _invoice(world, "ISSUED")
    type(invoice).objects.filter(pk=invoice.pk).update(sent_to_client_at=None)
    invoice.refresh_from_db()
    return invoice


def _sent_facts(world, invoice):
    from finance.serializers_receivables import card as receivable_card

    invoice.refresh_from_db()
    card = receivable_card(invoice, may_pay=False)
    return card["sent_to_client"], card["sent_to_client_on"]


def test_card_says_not_sent_until_the_window(world, contacts):
    assert _sent_facts(world, _unsent(world)) == (False, None)


def test_card_says_when_it_was_sent_through_the_window(world, contacts, django_capture_on_commit_callbacks):
    invoice = _unsent(world)
    with patch("crm.tasks.send_document_link_email"):
        with django_capture_on_commit_callbacks(execute=True):
            send_invoice(invoice, world["seller_user"], outbox.window("invoice", invoice)["token"])
    assert _sent_facts(world, invoice) == (True, timezone.localdate())


def test_backfilled_date_is_not_presented_as_a_sending_time(world, contacts):
    """finance/0009 записала в признак дату выставления — это не время отправки."""
    invoice = _unsent(world)
    earlier = timezone.localdate() - timedelta(days=30)
    type(invoice).objects.filter(pk=invoice.pk).update(issued_at=earlier, sent_to_client_at=earlier)
    assert _sent_facts(world, invoice) == (True, None)


def test_window_of_a_cancelled_invoice_is_refused(world, contacts):
    from crm.tests.test_action_notification_recipients import _with_role

    accountant = _with_role(world, "accountant-gone@g3.test", "finance.invoice")
    invoice = _invoice(world, "CANCELLED")
    response = api(accountant).get(f"/api/v1/crm/invoices/{invoice.pk}/send-window/")
    assert response.status_code == 409 and response.json()["detail"] == outbox.NOT_SENDABLE
