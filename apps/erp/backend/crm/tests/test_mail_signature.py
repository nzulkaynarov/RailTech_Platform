# flake8: noqa: F811  (fixtures `world`/`lookups` are imported from test_post_contract_emails)
"""DOC-MAIL-STD, SIG-1: подпись письма с документом — исполнитель заявки (стандарт документов §9).

ERP подпись не собирает: письмо не несёт полей `executor_*`, ERP называет CRM только исполнителя (id сотрудника в CRM) и
вид письма «документ»; подпись строит CRM («Прямой контакт», `apps/crm`). Исполнитель — `deal.manager`, иначе `assigned_to`;
автор КП (`prepared_by`) и директор в подпись не попадают, пока исполнитель есть. После «Передать коллеге» — новый."""

from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone
from integration.models import CrmUserMapping

from accounts.models import CompanyMember, CustomUser, WorkspaceRole
from core.tenant import own_company_id
from crm.services.request_executor import signature_request
from crm.tests.test_post_contract_emails import _invoice, lookups, world  # noqa: F401,F811  (fixtures)
from notifications.emails import SIGNATURE_TEXT_CLOSE, SIGNATURE_TEXT_OPEN


def _person(email, first, last="Тестов", position="Менеджер", phone="+998 90 111 11 11", crm_id=None):
    person = CustomUser.objects.create_user(
        email=email, username=email, password="x", first_name=first, last_name=last, position=position, phone=phone
    )
    if crm_id is not None:
        CrmUserMapping.objects.create(crm_user_id=crm_id, user=person)
    own = own_company_id()
    CompanyMember.objects.create(
        user=person, company_id=own, role=WorkspaceRole.objects.get(code="OWNER"), is_active=True
    )
    return person


def _contact(world):
    from parties.models import Contact

    contact = Contact.objects.create(company=world["buyer_co"], name="Контакт", email="c@buyer.example")
    world["deal"].contact = contact
    world["deal"].save(update_fields=["contact"])
    return contact


def _executor_id(deal):
    return signature_request(deal)["executor_id"]


def test_signature_is_the_executor_never_the_author_or_a_deactivated_person(world):
    deal = world["deal"]
    manager = _person("manager@own.example", "Мария", crm_id=501)
    assignee = _person("assignee@own.example", "Андрей", crm_id=502)
    author = _person("author@own.example", "Артём", crm_id=503)
    deal.manager, deal.assigned_to = manager, assignee
    deal.save(update_fields=["manager", "assigned_to"])
    assert signature_request(deal) == {"kind": "document", "executor_id": 501}
    deal.manager = None
    deal.save(update_fields=["manager"])
    assert _executor_id(deal) == 502
    deal.assigned_to = None
    deal.save(update_fields=["assigned_to"])
    assert _executor_id(deal) is None  # автор (`prepared_by`) не подставляется: подпишет компания
    deal.assigned_to = author
    deal.save(update_fields=["assigned_to"])
    CustomUser.objects.filter(pk=author.pk).update(is_active=False)
    deal.refresh_from_db()
    assert _executor_id(deal) is None  # отключённый — не подписывает


def test_an_executor_unknown_to_crm_is_signed_by_the_company(world):
    deal = world["deal"]
    deal.manager = _person("nomap@own.example", "Мария")  # нет сопоставления с CRM
    deal.save(update_fields=["manager"])
    assert signature_request(deal) == {"kind": "document", "executor_id": None}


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
    return send.call_args


def _no_signature_fields(context):
    assert not [key for key in context if key.startswith("executor_")], "ERP подпись не собирает"


def test_quote_letter_names_the_executor_to_crm_and_after_a_handover_the_new_one(world, settings, tmp_path):
    _contact(world)
    author = _person("author@own.example", "Артём", crm_id=700)
    manager = _person("manager@own.example", "Мария", crm_id=701)
    colleague = _person("colleague@own.example", "Константин", crm_id=702)
    world["deal"].manager = manager
    world["deal"].save(update_fields=["manager"])
    call = _send_quote(world, settings, tmp_path, author)
    _no_signature_fields(call.args[1])
    assert call.kwargs["signature"] == {"kind": "document", "executor_id": 701}
    # «Передать коллеге» меняет `deal.manager`: следующее письмо подписывает он, не автор и не прежний исполнитель
    world["deal"].manager = colleague
    world["deal"].save(update_fields=["manager"])
    call = _send_quote(world, settings, tmp_path, author)
    assert call.kwargs["signature"] == {"kind": "document", "executor_id": 702}


def test_document_letter_names_the_executor_after_a_handover(world):
    from crm.services.document_letters import deliver_document_letter

    contact = _contact(world)
    invoice = _invoice(world, "ISSUED")
    invoice.due_date = timezone.localdate()
    invoice.save()
    first = _person("first@own.example", "Мария", crm_id=801)
    colleague = _person("colleague@own.example", "Константин", crm_id=802)
    for person, crm_id in ((first, 801), (colleague, 802)):
        world["deal"].manager = person
        world["deal"].save(update_fields=["manager"])
        with patch("notifications.emails.send_templated_email") as send:
            deliver_document_letter("invoice", invoice.pk, contact.email, "Контакт")
        _no_signature_fields(send.call_args.args[1])
        assert send.call_args.kwargs["signature"] == {"kind": "document", "executor_id": crm_id}


@pytest.mark.django_db
def test_the_letter_carries_the_mark_of_the_signature_and_not_the_lines_of_it():
    from notifications.emails import _render_bodies

    context = {
        "signed": True,
        "signature_open": SIGNATURE_TEXT_OPEN,
        "signature_close": SIGNATURE_TEXT_CLOSE,
        "seller_name": "Свой",
        "quote_number": "Q-1",
        "quote_version": 1,
        "total_incl_vat": "1",
        "valid_until": "—",
    }
    _subject, text, html = _render_bodies("quote_sent", context)
    assert SIGNATURE_TEXT_OPEN in text and SIGNATURE_TEXT_CLOSE in text
    assert "<!--rt-signature-->" in html and "<!--/rt-signature-->" in html
    assert "Т:" not in text and "E:" not in text  # телефон и почту печатает CRM, не шаблон ERP
