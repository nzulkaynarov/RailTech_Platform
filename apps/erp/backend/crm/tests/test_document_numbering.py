"""Race-safe document numbering (replaces count()+1 → duplicate-number 500)."""

import datetime

import pytest
from django.db import transaction
from django.utils import timezone

from crm.models import DocumentSequence
from crm.services.numbering import next_document_number


@pytest.mark.django_db
def test_numbers_are_sequential_and_formatted():
    year = timezone.localdate().year
    with transaction.atomic():
        first = next_document_number("INV", "INV")
        second = next_document_number("INV", "INV")
        third = next_document_number("INV", "INV")
    assert [first, second, third] == [f"INV-{year}/001", f"INV-{year}/002", f"INV-{year}/003"]
    assert DocumentSequence.objects.get(doc_type="INV", year=year).last_value == 3


@pytest.mark.django_db
def test_counters_are_independent_per_doc_type():
    year = timezone.localdate().year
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
    year = timezone.localdate().year
    with transaction.atomic():
        next_document_number("INV", "INV")
    with transaction.atomic():
        next_document_number("INV", "INV")
    assert DocumentSequence.objects.filter(doc_type="INV", year=year).count() == 1


def _freeze(monkeypatch, iso: str):
    """`freezegun` в образе тестов нет — подменяем `django.utils.timezone.now`, как `test_midnight_boundary`."""
    frozen = datetime.datetime.fromisoformat(iso)
    monkeypatch.setattr("django.utils.timezone.now", lambda: frozen)


@pytest.mark.django_db
def test_number_year_is_new_after_tashkent_midnight_while_utc_is_still_old(monkeypatch):
    """02:00 1 января 2027 по Ташкенту — в UTC ещё 31 декабря 2026: номер и счётчик уже 2027."""
    _freeze(monkeypatch, "2026-12-31T21:00:00+00:00")
    with transaction.atomic():
        number = next_document_number("INV", "INV")
    assert number == "INV-2027/001"
    assert DocumentSequence.objects.filter(doc_type="INV", year=2027, last_value=1).count() == 1
    assert not DocumentSequence.objects.filter(doc_type="INV", year=2026).exists()


@pytest.mark.django_db
def test_number_year_is_old_before_tashkent_midnight_and_counter_restarts_after(monkeypatch):
    """23:00 31 декабря по Ташкенту — ещё 2026 (счётчик растёт), через три часа — 2027 с единицы."""
    _freeze(monkeypatch, "2026-12-31T18:00:00+00:00")
    with transaction.atomic():
        first = next_document_number("INV", "INV")
        second = next_document_number("INV", "INV")
    _freeze(monkeypatch, "2026-12-31T21:00:00+00:00")
    with transaction.atomic():
        after = next_document_number("INV", "INV")
    assert [first, second, after] == ["INV-2026/001", "INV-2026/002", "INV-2027/001"]
