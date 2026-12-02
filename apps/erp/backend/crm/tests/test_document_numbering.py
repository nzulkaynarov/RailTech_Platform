"""Race-safe document numbering (replaces count()+1 → duplicate-number 500)."""

import pytest
from django.db import transaction
from django.utils import timezone

from crm.models import DocumentSequence
from crm.services.numbering import next_document_number


@pytest.mark.django_db
def test_numbers_are_sequential_and_formatted():
    year = timezone.now().year
    with transaction.atomic():
        first = next_document_number("INV", "INV")
        second = next_document_number("INV", "INV")
        third = next_document_number("INV", "INV")
    assert [first, second, third] == [f"INV-{year}/001", f"INV-{year}/002", f"INV-{year}/003"]
    assert DocumentSequence.objects.get(doc_type="INV", year=year).last_value == 3


@pytest.mark.django_db
def test_counters_are_independent_per_doc_type():
    year = timezone.now().year
    with transaction.atomic():
        inv = next_document_number("INV", "INV")
        act = next_document_number("ACT", "ACT")
        ct = next_document_number("CT", "CT")
    assert inv == f"INV-{year}/001"
    assert act == f"ACT-{year}/001"
    assert ct == f"CT-{year}/001"
    assert DocumentSequence.objects.count() == 3


@pytest.mark.django_db
def test_sequence_row_reused_not_recreated():
    """A second call for the same (doc_type, year) reuses the one locked row —
    no duplicate rows, which is what makes the number gap-free under concurrency."""
    year = timezone.now().year
    with transaction.atomic():
        next_document_number("INV", "INV")
    with transaction.atomic():
        next_document_number("INV", "INV")
    assert DocumentSequence.objects.filter(doc_type="INV", year=year).count() == 1


@pytest.mark.django_db
def test_year_follows_company_time_zone_not_utc(settings):
    """1 января 02:00 по Ташкенту — ещё 31 декабря в UTC: номер уже нового года."""
    from datetime import datetime
    from datetime import timezone as dt_timezone
    from unittest import mock

    from crm.services.numbering import next_document_number

    moment = datetime(2026, 12, 31, 21, 0, tzinfo=dt_timezone.utc)  # 02:00 1 января 2027 в Ташкенте
    with mock.patch("django.utils.timezone.now", return_value=moment):
        assert "2027" in next_document_number("INV", "INV")
