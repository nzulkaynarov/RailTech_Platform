"""ФРОНТ-1.6: итог письма находится, даже если адрес в журнале писем записан с заглавными буквами.

`send_templated_email` хранит адреса как переданы, а поиск `@>` в Postgres различает регистр: письмо «Sales@Steel.Example»
после отказа почты оставалось «передано — ждём ответа». Проверяются все три вида писем с итогом на экране."""

from datetime import timedelta

import pytest
from django.utils import timezone

from core.models import EmailLog
from notifications.mail_fact import FAILED, delivery_fact, logged_fact

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("template", ["price_request", "partner_document_sent", "portal_invitation"])
@pytest.mark.parametrize("asked", ["Sales@Steel.Example", "sales@steel.example", " SALES@STEEL.EXAMPLE "])
def test_failed_result_is_found_for_any_case_of_the_address(template, asked):
    now = timezone.now()
    EmailLog.objects.create(
        template=template,
        subject="s",
        from_email="crm",
        to_emails=["Sales@Steel.Example"],
        status=EmailLog.STATUS_FAILED,
        error="smtp_not_configured: no host",
    )
    assert logged_fact(template, asked, now) == (FAILED, "smtp_not_configured")
    assert delivery_fact(template, asked, now, until=now + timedelta(minutes=1)) == (FAILED, "smtp_not_configured")


def test_other_address_or_template_is_not_confused():
    now = timezone.now()
    EmailLog.objects.create(
        template="price_request",
        subject="s",
        from_email="crm",
        to_emails=["A@x.example"],
        status=EmailLog.STATUS_FAILED,
    )
    assert logged_fact("price_request", "b@x.example", now) is None
    assert logged_fact("portal_invitation", "a@x.example", now) is None
