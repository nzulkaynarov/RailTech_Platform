# flake8: noqa: F811  (fixtures are imported from test_document_delivery)
"""SIGN-POS, SIG-1: письмо созданного документа — язык контакта-получателя (как у КП); подпись строит CRM по исполнителю."""

from unittest.mock import patch

import pytest
from integration.models import CrmUserMapping
from portal.tests.conftest import join_own_company

from accounts.models import Company, CustomUser
from core.models import StaffPosition
from core.tenant import own_company_id
from crm.tests.test_document_delivery import _issue, lookups, world  # noqa: F401,F811  (fixtures)

pytestmark = pytest.mark.django_db


def _executor(world):
    StaffPosition.objects.get_or_create(
        code="sales_manager",
        defaults={"name": "Менеджер по продажам", "name_uz": "Sotuv menejeri", "name_en": "Sales manager"},
    )
    person = CustomUser.objects.create_user(
        email="uz-gen@own.example", username="uz-gen", password="x", first_name="Мария", position="Менеджер по продажам"
    )
    CrmUserMapping.objects.create(crm_user_id=9101, user=person, provision_snapshot={"position_code": "sales_manager"})
    join_own_company(person, Company.objects.get(pk=own_company_id()))
    world["deal"].manager = person
    world["deal"].save(update_fields=["manager"])


def _set_contact(world, language):
    from parties.models import Contact

    contact = Contact.objects.create(
        company=world["buyer_co"], name="Контакт", email="c@buyer.example", language=language
    )
    world["deal"].contact = contact
    world["deal"].save(update_fields=["contact"])
    return contact


def test_generated_document_letter_is_in_the_recipient_language(world):
    from crm.tasks import send_document_email
    from crm.tests.test_document_delivery import _issue

    contact = _set_contact(world, "uz")
    _executor(world)
    document = _issue(world)
    with patch("notifications.emails.send_templated_email") as send:
        send_document_email(document.pk, contact.email)
    assert send.call_args.kwargs["signature"] == {"kind": "document", "executor_id": 9101}
    assert "executor_position" not in send.call_args.args[1]
    assert send.call_args.kwargs["language"] == "uz"


def test_generated_document_letter_without_a_recipient_language_stays_russian(world):
    from crm.tasks import send_document_email
    from crm.tests.test_document_delivery import _issue

    _executor(world)
    _set_contact(world, "")
    document = _issue(world)
    with patch("notifications.emails.send_templated_email") as send:
        send_document_email(document.pk, "client@buyer.example")
    assert send.call_args.kwargs["signature"] == {"kind": "document", "executor_id": 9101}
    assert not send.call_args.kwargs["language"]
