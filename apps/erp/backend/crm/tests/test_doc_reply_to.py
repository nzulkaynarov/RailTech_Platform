# flake8: noqa: F811  (fixtures `world`/`lookups` are imported from test_post_contract_emails)
"""DOC-REPLY-TO: письма с документами контрагенту несут адрес для ответа — исполнитель заявки (DECISIONS 2026-12-15).

Общий ящик компании добавляет почтовый сервис CRM (его тест — в CRM); здесь — что каждое письмо документа просит
адрес исполнителя и что у исполнителя без почты просьбы нет."""

from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone

from crm.services.request_executor import reply_to_for
from crm.tests.test_post_contract_emails import lookups, world  # noqa: F401,F811  (fixtures)
from crm.tests.test_text_rule_sc7 import _invoice

MANAGER = "manager@own.example"


def _manager(world, email=MANAGER):
    from accounts.models import CustomUser

    person = CustomUser.objects.create_user(email=email or "nomail@own.example", username=f"m-{email}", password="x")
    if not email:
        person.email = ""
        person.save(update_fields=["email"])
    world["deal"].manager = person
    world["deal"].save(update_fields=["manager"])
    return person


def _issued_invoice(world):
    invoice = _invoice(world, "ISSUED")
    invoice.due_date = timezone.localdate()
    invoice.save()
    return invoice


def _contact(world):
    from parties.models import Contact

    contact = Contact.objects.create(company=world["buyer_co"], name="Контакт", email="c@buyer.example")
    world["deal"].contact = contact
    world["deal"].save(update_fields=["contact"])
    return contact


def test_helper_gives_executor_then_fallback_then_nothing(world):
    deal = world["deal"]
    assert reply_to_for(deal) == []
    assert reply_to_for(None) == []
    author = world["seller_user"]
    assert reply_to_for(deal, author) == [author.email]
    _manager(world)
    deal.refresh_from_db()
    assert reply_to_for(deal, author) == [MANAGER]  # исполнитель важнее автора
    _manager(world, email="")
    deal.refresh_from_db()
    assert reply_to_for(deal) == []  # у исполнителя нет почты — просьбы нет, ящик компании добавит CRM


@pytest.mark.parametrize("kind", ["invoice", "contract"])
def test_invoice_and_contract_letters_ask_the_executor_address(world, kind):
    from crm.services.document_letters import deliver_document_letter

    contact = _contact(world)
    _manager(world)
    doc = _issued_invoice(world) if kind == "invoice" else world["contract"]
    with patch("notifications.emails.send_templated_email") as send:
        deliver_document_letter(kind, doc.pk, contact.email, "Контакт")
    assert send.call_args.kwargs["reply_to"] == [MANAGER]


def test_letter_of_an_executor_without_mail_asks_no_personal_address(world):
    from crm.services.document_letters import deliver_document_letter

    contact = _contact(world)
    _manager(world, email="")
    invoice = _issued_invoice(world)
    with patch("notifications.emails.send_templated_email") as send:
        deliver_document_letter("invoice", invoice.pk, contact.email, "Контакт")
    assert send.call_args.kwargs["reply_to"] == []


def test_quote_letter_asks_the_executor_address(world, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    from crm.tasks import send_quote_email

    _manager(world)
    _contact(world)
    quote = world["contract"].quote
    quote.pdf_file.save("quote.pdf", ContentFile(b"%PDF-1.4"))
    with patch("notifications.emails.send_templated_email") as send, patch("crm.tasks._render_pdf_for"):
        result = send_quote_email(quote.id)
    assert send.called, f"письмо КП не ушло: {result}"
    assert send.call_args.kwargs["reply_to"] == [MANAGER]
