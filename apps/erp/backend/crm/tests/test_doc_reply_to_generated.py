# flake8: noqa: F811  (fixtures are imported from test_document_delivery)
"""DOC-REPLY-TO: письмо созданного документа (`generated-documents/{id}/send-email`) просит адрес исполнителя заявки."""

from unittest.mock import patch

from portal.tests.conftest import join_own_company

from accounts.models import Company, CustomUser
from core.tenant import own_company_id
from crm.tests.test_document_delivery import _issue, lookups, world  # noqa: F401,F811  (fixtures)


def test_generated_document_letter_asks_the_executor_address(world):
    from crm.tasks import send_document_email

    manager = CustomUser.objects.create_user(email="m@own.example", username="m-own", password="x")
    join_own_company(manager, Company.objects.get(pk=own_company_id()))
    world["deal"].manager = manager
    world["deal"].save(update_fields=["manager"])
    document = _issue(world)
    with patch("notifications.emails.send_templated_email") as send:
        send_document_email(document.pk, "client@buyer.example")
    assert send.call_args.kwargs["reply_to"] == ["m@own.example"]


def test_generated_document_letter_without_executor_mail_asks_nothing(world):
    from crm.tasks import send_document_email

    document = _issue(world)
    with patch("notifications.emails.send_templated_email") as send:
        send_document_email(document.pk, "client@buyer.example")
    assert send.call_args.kwargs["reply_to"] == []
