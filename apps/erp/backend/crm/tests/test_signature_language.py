# flake8: noqa: F811  (fixtures `world`/`lookups` are imported from test_post_contract_emails)
"""SIGN-POS, SIG-1: язык подписи — язык получателя. ERP называет исполнителя и язык письма (`language`), должность на языке
получателя печатает CRM из своего справочника; здесь проверено, что до CRM доходит и то и другое."""

from unittest.mock import patch

import pytest
from django.utils import timezone
from integration.models import CrmUserMapping

from core.models import StaffPosition
from crm.tests.test_mail_signature import _contact, _person, _send_quote
from crm.tests.test_post_contract_emails import _invoice, lookups, world  # noqa: F401,F811  (fixtures)

pytestmark = pytest.mark.django_db


def _executor(world, email="uz-exec@own.example"):
    StaffPosition.objects.get_or_create(
        code="sales_manager",
        defaults={"name": "Менеджер по продажам", "name_uz": "Sotuv menejeri", "name_en": "Sales manager"},
    )
    person = _person(email, "Мария", position="Менеджер по продажам")
    CrmUserMapping.objects.create(crm_user_id=9100, user=person, provision_snapshot={"position_code": "sales_manager"})
    world["deal"].manager = person
    world["deal"].save(update_fields=["manager"])
    return person


def _uz_contact(world):
    contact = _contact(world)
    contact.language = "uz"
    contact.save(update_fields=["language"])
    return contact


def test_quote_letter_signature_is_in_the_recipient_language(world, settings, tmp_path):
    _uz_contact(world)
    person = _executor(world)
    call = _send_quote(world, settings, tmp_path, person)
    assert call.kwargs["language"] == "uz"
    assert call.kwargs["signature"] == {"kind": "document", "executor_id": 9100}
    assert "executor_position" not in call.args[1]


def test_document_letter_signature_is_in_the_recipient_language(world):
    from crm.services.document_letters import deliver_document_letter

    contact = _uz_contact(world)
    _executor(world)
    invoice = _invoice(world, "ISSUED")
    invoice.due_date = timezone.localdate()
    invoice.save()
    with patch("notifications.emails.send_templated_email") as send:
        deliver_document_letter("invoice", invoice.pk, contact.email, "Контакт")
    assert send.call_args.kwargs["language"] == "uz"
    assert send.call_args.kwargs["signature"] == {"kind": "document", "executor_id": 9100}
    assert "executor_position" not in send.call_args.args[1]
