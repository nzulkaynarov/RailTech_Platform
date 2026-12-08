"""CLIENT-TRUTH F5: первый вход контакта не приносит в колокольчик прошлое компании.

Уведомления созданы для контакта до приглашения — после первого входа они прочитаны (остаются в ленте); новее приглашения и
повторные входы — не трогаются.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from parties.models import Contact
from portal.models import NoticeEmailState, PortalNotice
from portal.services.tokens import issue_portal_session

pytestmark = pytest.mark.django_db


def _notice(contact, n: int, *, created_at, state=NoticeEmailState.NONE) -> PortalNotice:
    row = PortalNotice.objects.create(
        company=contact.company,
        contact=contact,
        kind="invoice_issued",
        group="money",
        object_type="invoice",
        object_id=n,
        action="issued",
        text_key="invoice_issued",
        link="/invoices",
        dedup_key=f"backlog:{n}",
        email_state=state,
    )
    PortalNotice.objects.filter(pk=row.pk).update(created_at=created_at)
    return row


@pytest.fixture
def invited(client_company):
    return Contact.objects.create(
        company=client_company,
        name="New Colleague",
        email="new@client.example",
        invited_at=timezone.now() - timedelta(hours=1),
    )


def test_first_login_marks_older_notices_read_and_keeps_newer(invited):
    old = _notice(invited, 1, created_at=timezone.now() - timedelta(days=30))
    pending = _notice(invited, 2, created_at=timezone.now() - timedelta(days=2), state=NoticeEmailState.PENDING)
    fresh = _notice(invited, 3, created_at=timezone.now() - timedelta(minutes=5))

    issue_portal_session(invited, "magic_link")

    for row in (old, pending, fresh):
        row.refresh_from_db()
    assert old.read_at is not None
    assert pending.read_at is not None and pending.email_state == NoticeEmailState.CANCELLED
    assert fresh.read_at is None  # пришло после приглашения — человек его ещё не видел
    assert PortalNotice.objects.filter(contact=invited).count() == 3  # лента не обеднела


def test_repeat_login_does_not_touch_unread(invited):
    issue_portal_session(invited, "magic_link")
    later = _notice(invited, 4, created_at=timezone.now() - timedelta(days=3))

    issue_portal_session(invited, "magic_link")

    later.refresh_from_db()
    assert later.read_at is None


def test_not_invited_contact_gets_everything_read_at_first_login(client_company):
    """Вход по ссылке документа без приглашения: границей служит момент входа."""
    contact = Contact.objects.create(company=client_company, name="Guest Link", email="g@client.example")
    old = _notice(contact, 5, created_at=timezone.now() - timedelta(days=9))

    issue_portal_session(contact, "magic_link")

    old.refresh_from_db()
    assert old.read_at is not None
