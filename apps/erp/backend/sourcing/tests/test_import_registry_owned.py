"""ИМП-1б-2: `import_id` импорта, который читает разбор реестра (есть `ImportDraft`), в запросах прежнего входа
(«Проверить» прайс, «Разобрать заявку») недопустим: итог чужого импорта запросом сотрудника не меняется."""

from unittest import mock

import pytest
from ai.models import ImportDraft
from ai.services.legacy_read import report_result
from integration.tests import bus_support

from catalog.tests.test_cat1_supplier_prices import _row, _upload, _xlsx, world  # noqa: F401  # фикстура мира
from crm.tests.test_calc import _api, _url
from crm.tests.test_calc import world as calc_world  # noqa: F401

pytestmark = pytest.mark.django_db

OWNED = "6f1d0c52-3a5e-4c0b-9a39-5b2f7c1d8e20"
FREE = "6f1d0c52-3a5e-4c0b-9a39-5b2f7c1d8e21"
PARSED = "uz.railtech.erp.import.parsed.v1"


@pytest.fixture
def draft():
    return ImportDraft.objects.create(
        import_id=OWNED, number="IMP-1", file_name="p.xlsx", file_sha256="0" * 64,
        source_kind="mail", author_kind="employee", author_ref=7,
    )  # fmt: skip


def _parsed():
    return [e for e in bus_support.published() if e["type"] == PARSED]


def test_check_price_refuses_an_import_id_that_has_its_own_draft(world, draft, monkeypatch):  # noqa: F811
    response, captured = _upload(world, "supply", _xlsx([_row()]), monkeypatch, dry_run="true", import_id=OWNED)
    assert response.status_code == 400 and response.json() == {"detail": "IMPORT_ID_INVALID"}
    assert captured == {}, "задание не поставлено"
    assert _parsed() == []


def test_check_price_accepts_an_import_id_without_a_draft(world, monkeypatch):  # noqa: F811
    response, captured = _upload(world, "supply", _xlsx([_row()]), monkeypatch, dry_run="true", import_id=FREE)
    assert response.status_code != 400 and captured["options"]["import_id"] == FREE


def test_parse_request_refuses_an_import_id_that_has_its_own_draft(calc_world, draft, settings):  # noqa: F811
    settings.AI_IMPORT_ENABLED = True
    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
        response = _api(calc_world["supply"]).post(
            _url(calc_world, "parse/") + f"?import_id={OWNED}", {"text": "Нужны 2 стрелочных перевода"}, format="json"
        )
    assert response.status_code == 400 and response.json() == {"detail": "IMPORT_ID_INVALID"}
    queued.assert_not_called()


def test_report_result_never_publishes_for_an_import_with_its_own_draft(draft):
    report_result(OWNED, None, {"error": "name_column_not_found"})  # автор null — как у ERP без отображения
    report_result(OWNED, 99, {"error": "name_column_not_found"})
    assert _parsed() == []
    report_result(FREE, 99, {"error": "name_column_not_found"})
    assert len(_parsed()) == 1
