# flake8: noqa: F811  (fixtures are imported from sibling tests)
"""WAY-TAILS-1: окно «Отправка» обещает каждому получателю каналы — после «Отправить» каждый обещанный канал получил
своё: письмо на адрес получателя, уведомление в Кабинете. «Почта» получателя, которого нет в получателях документов
сделки, — это письмо-уведомление Кабинета (без PDF): оно уходит своей очередью."""

from unittest.mock import patch

import pytest
from django.core import mail
from django.utils import timezone
from portal.models_notices import PortalNotice
from portal.services import doc_links
from portal.services.notices import send_due_emails

from crm.services import document_letters, invoice_lifecycle
from crm.tests.projects_world import api
from crm.tests.test_action_notification_recipients import _with_role
from crm.tests.test_post_contract_emails import _invoice, contacts, lookups, world  # noqa: F401
from notifications.models import EmailLog

pytestmark = pytest.mark.django_db


def test_every_channel_the_window_promises_is_used(world, contacts, settings, django_capture_on_commit_callbacks):
    settings.OWN_COMPANY_ID = world["seller_co"].pk
    accountant = _with_role(world, "acc@promise.test", "finance.invoice")
    invoice = _invoice(world, "ISSUED", due_date=timezone.localdate())
    # второй получатель: ему уже уходил документ этой сделки (вместе с контактом заявки)
    doc_links.mint_contact_link("invoice", invoice, contacts["telegram"])
    url = f"/api/v1/crm/invoices/{invoice.pk}"

    window = api(accountant).get(f"{url}/send-window/").json()
    promised = {person["address"]: set(person["channels"]) for person in window["recipients"]}
    assert set(promised) == {contacts["plain"].email, contacts["telegram"].email}

    with (
        # без брокера: задача письма с документом выполняется на месте, после коммита
        patch(
            "crm.tasks.send_document_link_email.delay",
            side_effect=lambda *args: document_letters.deliver_document_letter(*args),
        ),
        patch("portal.tasks.send_notice_email.delay"),
        django_capture_on_commit_callbacks(execute=True),
    ):
        response = api(accountant).post(f"{url}/send/", {"send_token": window["token"]}, format="json")
    assert response.status_code == 200, response.content
    send_due_emails()

    for address, channels in promised.items():
        if "email" in channels:
            assert any(address in letter.to for letter in mail.outbox), address
        if "cabinet" in channels:
            assert PortalNotice.objects.filter(contact__email=address, kind="invoice_issued").exists(), address


def test_a_repeat_send_does_not_replace_the_first_sending_day(
    world, contacts, settings, django_capture_on_commit_callbacks
):
    settings.OWN_COMPANY_ID = world["seller_co"].pk
    accountant = _with_role(world, "acc@repeat.test", "finance.invoice")
    invoice = _invoice(world, "ISSUED", due_date=timezone.localdate())  # первая отправка — давно (`_SENT_ON`)
    url = f"/api/v1/crm/invoices/{invoice.pk}"
    first_day = invoice.sent_to_client_at
    token = api(accountant).get(f"{url}/send-window/").json()["token"]

    with (
        patch(
            "crm.tasks.send_document_link_email.delay",
            side_effect=lambda *args: document_letters.deliver_document_letter(*args),
        ),
        patch("portal.tasks.send_notice_email.delay"),
        django_capture_on_commit_callbacks(execute=True),
    ):
        assert api(accountant).post(f"{url}/send/", {"send_token": token}, format="json").status_code == 200

    invoice.refresh_from_db()
    # «Отправлен клиенту» на карточке — первая передача: повтор и напоминание её не переписывают
    assert invoice.sent_to_client_at == first_day
    sent, day = invoice_lifecycle.client_sending(invoice)
    assert sent is True and day != timezone.localdate()
