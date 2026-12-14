"""IMPORT-DICT-1: справочник файлом через окно «Импорт» — проверка до записи, «было → стало», запись одной транзакцией,
повтор того же файла без дублей, происхождение записанных полей, право `settings.edit`."""

from __future__ import annotations

import io
import uuid

import pytest
from ai.models import ImportDraft, ImportDraftRow
from ai.services import review
from ai.services.recognition import recognize
from openpyxl import Workbook
from rest_framework.test import APIClient

from core.models.provenance import FieldOrigin
from master_data import dictionaries as svc
from master_data import dictionary_file as files
from master_data.models import Country

pytestmark = pytest.mark.django_db

HEADER = ["code", "name_ru", "name_uz", "name_en", "active", "alpha3", "iso_numeric", "vat_rate"]


@pytest.fixture
def import_id():
    return uuid.uuid4()


@pytest.fixture
def admin(user_factory):
    return user_factory(email="boss@example.com", username="boss", is_superuser=True)


@pytest.fixture
def client(admin):
    api = APIClient()
    api.force_authenticate(admin)
    return api


def csv_bytes(rows, header=HEADER):
    lines = [";".join(header), *(";".join(r) for r in rows)]
    return ("\n".join(lines)).encode("utf-8")


def xlsx_bytes(rows, header=HEADER):
    book = Workbook()
    sheet = book.active
    sheet.append(header)
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def make_draft(import_id, content, name="countries.csv", kind="countries"):
    result = recognize(content, name, type_hint="dictionary", policy="strict")
    assert result.state == "awaiting_review", result.reason
    draft = ImportDraft.objects.create(
        import_id=import_id,
        number="IMP-2026-0100",
        state=ImportDraft.STATE_REVIEW,
        type_hint="dictionary",
        proposed_type_code="dictionary",
        file_name=name,
        file_sha256="c" * 64,
        source_kind="platform",
        author_kind="employee",
        author_ref=5,
        rows_count=len(result.rows),
        header={"dictionary_kind": kind} if kind else {},
    )
    ImportDraftRow.objects.bulk_create(
        ImportDraftRow(draft=draft, position=n, data=row) for n, row in enumerate(result.rows, start=1)
    )
    return draft


# --- чтение файла: те же форматы и причины, что у прежнего входа ---------------------------------


@pytest.mark.parametrize("name,maker", [("c.csv", csv_bytes), ("c.xlsx", xlsx_bytes)])
def test_reads_xlsx_and_csv_into_rows(name, maker):
    result = recognize(
        maker([["QX", "Узбекистан", "", "", "да", "UZB", "860", "12"]]), name, type_hint="dictionary", policy="strict"
    )
    assert result.type_code == "dictionary"
    assert result.rows[0]["values"]["code"] == "QX"
    assert result.rows[0]["line"] == 2


@pytest.mark.parametrize(
    "content,name,reason",
    [
        (b"", "c.csv", "file_empty"),
        (b"\xff\xfe\x00bad", "c.csv", "not_utf8"),
        (csv_bytes([["QX", "x"]], header=["code", "name_uz"]), "c.csv", "missing_columns"),
        (b"PK\x03\x04junk", "c.xlsx", "unreadable_file"),
        (b"x", "c.pdf", "file_unsupported"),
    ],
)
def test_unreadable_files_name_the_reason(content, name, reason):
    result = recognize(content, name, type_hint="dictionary", policy="strict")
    assert (result.state, result.reason) == ("unreadable", reason)


def test_columns_come_from_the_kind_description():
    spec = svc.spec_of("countries")
    assert files.columns(spec) == [
        "code",
        "name_ru",
        "name_uz",
        "name_en",
        "active",
        "alpha3",
        "iso_numeric",
        "vat_rate",
    ]


# --- проверка до записи ---------------------------------------------------------------------------


def test_check_counts_added_changed_unchanged_and_shows_before_after(client, import_id):
    Country.objects.create(code="QY", alpha2="QY", name="Казахстан", is_active=True)
    Country.objects.create(code="QZ", alpha2="QZ", name="Киргизия", is_active=True)
    make_draft(
        import_id,
        csv_bytes(
            [
                ["QX", "Узбекистан", "", "", "да", "", "", ""],
                ["QY", "Казахстан (РК)", "", "", "", "", "", ""],
                ["QZ", "Киргизия", "", "", "", "", "", ""],
            ]
        ),
    )
    checked = review.check(import_id, None, resolve_supplier=lambda h: {})
    report = checked["report"]
    assert (report["added"], report["updated"], report["unchanged"], report["failed"]) == (1, 1, 1, 0)
    changed = next(r for r in report["rows"] if r["action"] == "update")
    assert changed["changes"] == [{"field": "name_ru", "before": "Казахстан", "after": "Казахстан (РК)"}]
    assert not Country.objects.filter(code="QX").exists()  # ничего не записано
    assert ImportDraft.objects.get(import_id=import_id).state == "awaiting_review"


def test_check_names_row_errors_and_blocks_apply(import_id, admin):
    make_draft(import_id, csv_bytes([["QX", "", "", "", "", "", "", ""], ["XX", "Икс", "", "", "maybe", "", "", ""]]))
    report = review.check(import_id, None, resolve_supplier=lambda h: {})["report"]
    assert report["failed"] == 2
    reasons = {(e["field"], e["reason"]) for row in report["rows"] for e in row["errors"]}
    assert ("name_ru", "required") in reasons and ("active", "invalid") in reasons
    with pytest.raises(review.ReviewError) as caught:
        review.apply(import_id, admin)
    assert caught.value.code == "dictionary_errors"
    assert not Country.objects.filter(code__in=["QX", "QY"]).exists()


def test_without_a_chosen_kind_nothing_is_checked(import_id):
    make_draft(import_id, csv_bytes([["QX", "Узбекистан", "", "", "", "", "", ""]]), kind=None)
    with pytest.raises(review.ReviewError) as caught:
        review.check(import_id, None, resolve_supplier=lambda h: {})
    assert caught.value.code == "dictionary_kind_required"
    assert review.read(review.load(import_id))["can_apply"] is False


def test_window_columns_follow_the_chosen_kind(import_id):
    make_draft(import_id, csv_bytes([["QX", "Узбекистан", "", "", "", "", "", ""]]))
    data = review.read(review.load(import_id))
    assert data["dictionary"]["kind"] == "countries"
    assert [c["key"] for c in data["dictionary"]["columns"]] == files.columns(svc.spec_of("countries"))
    vat = next(c for c in data["dictionary"]["columns"] if c["key"] == "vat_rate")
    assert vat["name"]["ru"] == "Ставка НДС, %"
    assert {k["kind"] for k in data["dictionary"]["kinds"]} >= {"countries", "units", "banks"}


# --- запись ---------------------------------------------------------------------------------------


def test_apply_writes_rows_with_the_import_number_in_provenance(import_id, admin):
    Country.objects.create(code="QY", alpha2="QY", name="Казахстан", is_active=True)
    make_draft(
        import_id,
        csv_bytes(
            [["QX", "Узбекистан", "", "", "да", "UZB", "860", "12"], ["QY", "Казахстан (РК)", "", "", "", "", "", ""]]
        ),
    )
    result = review.apply(import_id, admin)
    assert (result["added"], result["updated"]) == (1, 1)
    assert Country.objects.get(code="QX").name == "Узбекистан"
    assert Country.objects.get(code="QY").name == "Казахстан (РК)"
    journal = FieldOrigin.objects.filter(origin_kind="import", record_type=Country._meta.label_lower)
    assert journal.exists()
    assert {row.origin_ref["import_id"] for row in journal} == {str(import_id)}
    assert (
        journal.filter(record_id=str(Country.objects.get(code="QY").pk), field="name_ru").get().previous_value
        == "Казахстан"
    )
    assert ImportDraft.objects.get(import_id=import_id).state == "applied"


def test_apply_is_all_or_nothing(import_id, admin, monkeypatch):
    make_draft(
        import_id,
        csv_bytes([["QX", "Узбекистан", "", "", "", "", "", ""], ["QY", "Казахстан", "", "", "", "", "", ""]]),
    )
    real = svc.create

    def boom(kind, data):
        if data["code"] == "QY":
            raise svc.DictionaryError(409, "CONFLICT", "x", {"reason": "code_taken"})
        return real(kind, data)

    monkeypatch.setattr(svc, "create", boom)
    with pytest.raises(review.ReviewError) as caught:
        review.apply(import_id, admin)
    assert caught.value.code == "dictionary_rejected"
    assert not Country.objects.filter(code__in=["QX", "QY"]).exists()
    assert FieldOrigin.objects.count() == 0


def test_second_apply_of_the_same_import_writes_nothing_more(import_id, admin):
    make_draft(import_id, csv_bytes([["QX", "Узбекистан", "", "", "", "", "", ""]]))
    first = review.apply(import_id, admin)
    again = review.apply(import_id, admin)
    assert again == first
    assert Country.objects.filter(code="QX").count() == 1


def test_uploading_the_same_file_again_does_not_duplicate_rows_without_a_code(admin):
    """Списки, где код выдаёт ERP (бренды): строка без кода с тем же названием — та же запись."""
    rows = [["", "Siemens", "", "", "", "", ""]]
    header = ["code", "name_ru", "name_uz", "name_en", "active", "country", "website"]
    for _ in range(2):
        iid = uuid.uuid4()
        make_draft(iid, csv_bytes(rows, header=header), name="brands.csv", kind="manufacturers")
        review.apply(iid, admin)
    from catalog.models import Manufacturer

    assert Manufacturer.objects.filter(name="Siemens").count() == 1


def test_generated_kind_second_file_reports_unchanged(admin):
    header = ["code", "name_ru", "name_uz", "name_en", "active", "country", "website"]
    first, second = uuid.uuid4(), uuid.uuid4()
    make_draft(
        first, csv_bytes([["", "Siemens", "", "", "", "", ""]], header=header), name="b.csv", kind="manufacturers"
    )
    review.apply(first, admin)
    make_draft(
        second, csv_bytes([["", "Siemens", "", "", "", "", ""]], header=header), name="b.csv", kind="manufacturers"
    )
    report = review.check(second, None, resolve_supplier=lambda h: {})["report"]
    assert (report["added"], report["unchanged"]) == (0, 1)


def test_applied_dictionary_import_cannot_be_cancelled(import_id, admin):
    make_draft(import_id, csv_bytes([["QX", "Узбекистан", "", "", "", "", "", ""]]))
    review.apply(import_id, admin)
    with pytest.raises(review.ReviewError) as caught:
        review.cancel(import_id, admin, may_cancel_applied=True)
    assert caught.value.code == "cancel_not_supported"


# --- право ----------------------------------------------------------------------------------------


def test_dictionary_import_needs_settings_edit_even_for_its_author(import_id, user_factory):
    make_draft(import_id, csv_bytes([["QX", "Узбекистан", "", "", "", "", "", ""]]))
    plain = user_factory(email="plain@example.com", username="plain")
    api = APIClient()
    api.force_authenticate(plain)
    response = api.get(f"/api/v1/ai/imports/{import_id}/review/")
    assert response.status_code == 403


def test_header_and_job_endpoints_work_for_a_dictionary(client, import_id, queue=None):
    make_draft(import_id, csv_bytes([["QX", "Узбекистан", "", "", "", "", "", ""]]), kind=None)
    done = client.put(f"/api/v1/ai/imports/{import_id}/header/", {"dictionary_kind": "countries"}, format="json")
    assert done.status_code == 200 and done.json()["dictionary"]["kind"] == "countries"
    bad = client.put(f"/api/v1/ai/imports/{import_id}/header/", {"dictionary_kind": "nope"}, format="json")
    assert bad.status_code == 422
