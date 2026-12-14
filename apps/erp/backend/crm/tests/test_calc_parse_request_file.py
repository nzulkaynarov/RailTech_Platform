"""CALC-PARSE-REQUEST-FILE: разбор файла, уже приложенного к заявке, идёт по его id — без повторной загрузки.

Тот же путь, что у `parse/` с файлом (`calc_parse_text` с `file_b64`), но байты читаются из сохранённого файла заявки:
второй копии в хранилище нет, чужой файл — 404, пока задание идёт, повтор возвращает его же номер.
"""

import base64
import io
from unittest import mock

import pytest
from django.core.cache import cache

from crm.models import Deal, DealStage
from crm.tests import test_calc
from crm.tests.test_deal_request_files import attach
from sourcing.models import Attachment, AttachmentKind

pytestmark = pytest.mark.django_db

world = test_calc.world
_api, _url = test_calc._api, test_calc._url


def _xlsx() -> bytes:
    import openpyxl

    book = openpyxl.Workbook()
    book.active.append(["Наименование", "Кол-во", "Ед."])
    book.active.append(["Болт путевой М22", 400, "шт."])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


def _post(world, file_id, user=None):
    return _api(user or world["supply"]).post(_url(world, f"parse-request-file/{file_id}/"))


def test_parse_by_file_id_takes_the_stored_bytes_through_the_same_job(world, settings):
    from sourcing.tasks_ai import FEATURE_HANDLERS

    settings.AI_IMPORT_ENABLED = True
    content = _xlsx()
    spec = attach(world["deal"], "заявка.xlsx", content)
    stored_before = Attachment.objects.count()

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
        response = _post(world, spec.pk)

    assert response.status_code == 202, response.content
    feature, payload = queued.call_args.kwargs["args"]
    assert feature == "calc_parse_text"  # тот же разбор, что у parse-file
    assert payload["filename"] == "заявка.xlsx" and base64.b64decode(payload["file_b64"]) == content
    assert Attachment.objects.count() == stored_before, "файл не копируется"
    rows = [{"name": "Болт путевой М22", "quantity": 400, "unit": "шт."}]
    with mock.patch("ai.services.intake.extract_request_items", return_value=rows) as extract:
        result = FEATURE_HANDLERS["calc_parse_text"](payload)
    assert extract.call_args.args == (content, "заявка.xlsx")
    assert result["proposal"][0]["name"] == "Болт путевой М22"


def test_a_file_of_another_request_is_refused(world, settings):
    settings.AI_IMPORT_ENABLED = True
    other = Deal.objects.create(title="Другая заявка", stage=DealStage.objects.first(), client=world["deal"].client)
    foreign = attach(other, "чужая.xlsx", _xlsx())

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
        response = _post(world, foreign.pk)

    assert response.status_code == 404
    queued.assert_not_called()


def test_only_request_sources_are_parsed(world, settings):
    settings.AI_IMPORT_ENABLED = True
    proof = attach(world["deal"], "подтверждение.xlsx", _xlsx(), kind=AttachmentKind.SUPPORTING)

    assert _post(world, proof.pk).status_code == 404


def test_the_right_to_build_a_quote_is_required(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    outsider = test_calc._user("nobody@demo.test")

    assert _post(world, spec.pk, outsider).status_code == 403


def test_a_file_of_an_unsupported_type_is_refused(world, settings):
    settings.AI_IMPORT_ENABLED = True
    bad = attach(world["deal"], "spec.xlsx", b"not a zip at all")

    response = _post(world, bad.pk)

    assert response.status_code == 400 and response.json() == {"detail": "FILE_TYPE_UNSUPPORTED"}


def test_ai_off_is_409(world, settings):
    settings.AI_IMPORT_ENABLED = False
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())

    response = _post(world, spec.pk)

    assert response.status_code == 409 and response.json() == {"detail": "AI_DISABLED"}


def test_a_repeat_while_the_job_runs_returns_the_same_task(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())

    with (
        mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued,
        mock.patch("celery.result.AsyncResult.ready", return_value=False),
    ):
        first = _post(world, spec.pk)
        second = _post(world, spec.pk)

    assert first.status_code == second.status_code == 202
    assert first.json()["task_id"] == second.json()["task_id"]
    assert queued.call_count == 1


def test_a_repeat_after_the_job_finished_starts_a_new_one(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())

    with (
        mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued,
        mock.patch("celery.result.AsyncResult.ready", return_value=True),
    ):
        first = _post(world, spec.pk)
        second = _post(world, spec.pk)

    assert first.json()["task_id"] != second.json()["task_id"]
    assert queued.call_count == 2
