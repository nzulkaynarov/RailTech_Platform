# flake8: noqa: F811  (fixtures `world`/`lookups` are imported from test_post_contract_emails)
"""DOC-MAIL-STD: подпись письма с документом — исполнитель заявки (стандарт документов §9) и экранирование.

Исполнитель — `deal.manager`, иначе `assigned_to`; автор КП (`prepared_by`) и директор в подпись не попадают, пока
исполнитель есть. После «Передать коллеге» подписывает новый исполнитель."""

from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone

from accounts.models import CustomUser
from crm.services.request_executor import signature_of
from crm.tests.test_post_contract_emails import _invoice, lookups, world  # noqa: F401,F811  (fixtures)


def _person(email, first, last="Тестов", position="Менеджер", phone="+998 90 111 11 11"):
    return CustomUser.objects.create_user(
        email=email, username=email, password="x", first_name=first, last_name=last, position=position, phone=phone
    )


def _contact(world):
    from parties.models import Contact

    contact = Contact.objects.create(company=world["buyer_co"], name="Контакт", email="c@buyer.example")
    world["deal"].contact = contact
    world["deal"].save(update_fields=["contact"])
    return contact


def test_signature_is_the_executor_never_the_author_or_a_deactivated_person(world):
    deal = world["deal"]
    manager = _person("manager@own.example", "Мария")
    assignee = _person("assignee@own.example", "Андрей")
    author = _person("author@own.example", "Артём")
    deal.manager, deal.assigned_to = manager, assignee
    deal.save(update_fields=["manager", "assigned_to"])
    assert signature_of(deal)["executor_name"] == manager.get_full_name()
    deal.manager = None
    deal.save(update_fields=["manager"])
    assert signature_of(deal)["executor_name"] == assignee.get_full_name()
    deal.assigned_to = None
    deal.save(update_fields=["assigned_to"])
    assert signature_of(deal) == {"signed": True}  # автор (`prepared_by`) не подставляется
    deal.assigned_to = author
    deal.save(update_fields=["assigned_to"])
    CustomUser.objects.filter(pk=author.pk).update(is_active=False)
    deal.refresh_from_db()
    assert signature_of(deal) == {"signed": True}  # отключённый — не подписывает


def _send_quote(world, settings, tmp_path, author, deal=None):
    from crm.tasks import send_quote_email

    settings.MEDIA_ROOT = tmp_path
    quote = world["contract"].quote
    quote.prepared_by = author
    quote.save(update_fields=["prepared_by"])
    quote.pdf_file.save("quote.pdf", ContentFile(b"%PDF-1.4"))
    with patch("notifications.emails.send_templated_email") as send, patch("crm.tasks._render_pdf_for"):
        result = send_quote_email(quote.id)
    assert send.called, f"письмо КП не ушло: {result}"
    return send.call_args.args[1]


def test_quote_letter_is_signed_by_the_executor_and_after_a_handover_by_the_new_one(world, settings, tmp_path):
    _contact(world)
    author = _person("author@own.example", "Артём")
    manager = _person("manager@own.example", "Мария")
    colleague = _person("colleague@own.example", "Константин")
    world["deal"].manager = manager
    world["deal"].save(update_fields=["manager"])
    context = _send_quote(world, settings, tmp_path, author)
    assert context["executor_name"] == manager.get_full_name() and context["signed"] is True
    assert context["executor_email"] == "manager@own.example"
    # «Передать коллеге» меняет `deal.manager`: следующее письмо подписывает он, не автор и не прежний исполнитель
    world["deal"].manager = colleague
    world["deal"].save(update_fields=["manager"])
    context = _send_quote(world, settings, tmp_path, author)
    assert context["executor_name"] == colleague.get_full_name()


def test_document_letter_is_signed_by_the_executor_after_a_handover(world):
    from crm.services.document_letters import deliver_document_letter

    contact = _contact(world)
    invoice = _invoice(world, "ISSUED")
    invoice.due_date = timezone.localdate()
    invoice.save()
    first = _person("first@own.example", "Мария")
    colleague = _person("colleague@own.example", "Константин")
    for person in (first, colleague):
        world["deal"].manager = person
        world["deal"].save(update_fields=["manager"])
        with patch("notifications.emails.send_templated_email") as send:
            deliver_document_letter("invoice", invoice.pk, contact.email, "Контакт")
        context = send.call_args.args[1]
        assert context["executor_name"] == person.get_full_name() and context["signed"] is True


@pytest.mark.django_db
def test_executor_name_and_position_are_escaped_in_the_letter():
    from notifications.emails import _render_bodies

    hostile = {
        "signed": True,
        "executor_name": '<script>alert("x")</script>',
        "executor_position": '"><img src=x onerror=alert(1)>',
        "executor_phone": "<b>1</b>",
        "executor_email": "a@b.example",
        "seller_name": "Свой",
        "quote_number": "Q-1",
        "quote_version": 1,
        "total_incl_vat": "1",
        "valid_until": "—",
    }
    _subject, text, html = _render_bodies("quote_sent", hostile)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<img" not in html and "<b>1</b>" not in html
    assert '<script>alert("x")</script>' in text  # текстовая часть — как есть, не HTML
