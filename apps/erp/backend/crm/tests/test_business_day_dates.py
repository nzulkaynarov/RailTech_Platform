"""INVOICE-DUE-LOCALDATE: a calendar date printed for people is the company day (TIME_ZONE), not the UTC day.

Frozen moment: 2026-12-13 03:30 Asia/Tashkent = 2026-12-12 22:30 UTC. UTC day is «yesterday»; the company day is the 13th.
Before the fix a term typed as 5 days became 4 for every invoice entered between 00:00 and 05:00 in Tashkent
(`timezone.now().date()` against `issued_at = timezone.localdate()`).
"""

import datetime

import pytest

from crm.services import document_preview

pytestmark = pytest.mark.django_db

NIGHT = datetime.datetime(2026, 12, 12, 22, 30, tzinfo=datetime.timezone.utc)
LOCAL_DAY = datetime.date(2026, 12, 13)


@pytest.fixture
def night(monkeypatch):
    monkeypatch.setattr("django.utils.timezone.now", lambda: NIGHT)
    return NIGHT


def test_the_fixture_moment_is_a_different_day_in_utc(night):
    from django.utils import timezone

    assert night.date() == datetime.date(2026, 12, 12)
    assert timezone.localdate() == LOCAL_DAY


def test_invoice_preview_due_date_is_counted_from_the_company_day(night):
    context, _blocks, _scalars, _template = document_preview._frame("INVOICE", None, {}, night)
    assert context["invoice"].due_date == LOCAL_DAY + datetime.timedelta(days=10)
