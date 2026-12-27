# flake8: noqa: F811  (fixtures are imported from the portal test modules)
"""DOC-REPLY-TO: письмо об уведомлении о документе (`portal_notice`: КП, счёт, акт, договор) просит ответ у исполнителя
заявки и помечено как письмо документа; прочие уведомления — без этого."""

import pytest
from django.core import mail
from portal.services import notices
from portal.tests.conftest import join_own_company
from portal.tests.test_doc_links_kinds import deal, quote  # noqa: F401  (fixtures)
from portal.tests.test_portal_notifications import _due_now, locmem, no_tg_contact  # noqa: F401  (fixtures)

from accounts.models import CustomUser

pytestmark = pytest.mark.django_db


def _send(kind, object_id, client_company, contact):
    rows = notices.notify(
        kind,
        company=client_company,
        object_id=object_id,
        object_number="N-1",
        params={"number": "N-1"},
        link="/quotes?focus=1",
        dedup=f"reply-to-{kind}",
        bot_reaches=True,
    )
    row = next(r for r in rows if r.contact_id == contact.pk)
    _due_now(row)
    assert notices.deliver_email(row.pk) == "sent"
    return mail.outbox[-1]


def test_a_document_notice_asks_the_executor_and_carries_the_document_mark(
    locmem, client_company, no_tg_contact, deal, quote, seller_company, settings
):
    settings.OWN_COMPANY_ID = seller_company.pk
    manager = CustomUser.objects.create_user(email="manager@own.example", username="m-own", password="x")
    join_own_company(manager, seller_company)
    deal.manager = manager
    deal.save(update_fields=["manager"])
    message = _send("quote_sent", quote.pk, client_company, no_tg_contact)
    assert message.reply_to == ["manager@own.example"]
    assert message.extra_headers["X-RT-Ref-Kind"] == "portal_notice"  # CRM по ref узнаёт письмо документа


def test_a_document_notice_of_an_executor_without_mail_asks_nobody_personally(
    locmem, client_company, no_tg_contact, deal, quote
):
    manager = CustomUser.objects.create_user(email="x@own.example", username="m-own", password="x")
    CustomUser.objects.filter(pk=manager.pk).update(email="")
    deal.manager = manager
    deal.save(update_fields=["manager"])
    assert _send("quote_sent", quote.pk, client_company, no_tg_contact).reply_to == []


def test_other_notices_are_not_document_letters(locmem, client_company, no_tg_contact):
    message = _send("delivery_eta_changed", 7, client_company, no_tg_contact)
    assert not message.reply_to and "X-RT-Ref-Kind" not in message.extra_headers
