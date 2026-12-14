"""CALC-PARSE-REQUEST-FILE: разбор файла, уже приложенного к заявке, идёт по его id — без повторной загрузки.

Тот же путь, что у `parse/` с файлом (`calc_parse_text` с `file_b64`), но байты читаются из сохранённого файла заявки:
второй копии в хранилище нет, чужой файл — 404, пока задание идёт, повтор возвращает его же номер.
"""

import base64
import io
import uuid
from unittest import mock

import pytest
from django.core.cache import cache
from kombu.exceptions import OperationalError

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
    assert second.json()["running"] is True and "running" not in first.json()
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


def test_a_concurrent_request_that_lost_the_claim_is_409_not_a_second_job(world, settings):
    from crm.services import calculation

    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    key = calculation._parse_request_file_key(world["deal"].pk, spec.pk, world["supply"])
    cache.set(key, {"pending": True}, timeout=60)  # соседний запрос ставит задание прямо сейчас

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
        response = _post(world, spec.pk)

    assert response.status_code == 409 and response.json() == {"detail": "PARSE_IN_PROGRESS"}
    queued.assert_not_called()


def test_a_file_over_the_limit_is_refused_by_its_stored_size_before_reading(world, settings):
    settings.AI_IMPORT_ENABLED = True
    settings.AI_IMPORT_MAX_BYTES = 10
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())

    with mock.patch("django.db.models.fields.files.FieldFile.open") as opened:
        response = _post(world, spec.pk)

    assert response.status_code == 400 and response.json() == {"detail": "FILE_TOO_LARGE"}
    opened.assert_not_called()


def test_a_file_missing_from_the_storage_is_an_honest_404_not_a_type_error(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    spec.file.storage.delete(spec.file.name)

    response = _post(world, spec.pk)

    assert response.status_code == 404 and response.json() == {"detail": "FILE_MISSING"}


def test_the_import_number_goes_to_the_job_like_in_the_upload_path(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    import_id = str(uuid.uuid4())

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
        response = _api(world["supply"]).post(_url(world, f"parse-request-file/{spec.pk}/?import_id={import_id}"))

    assert response.status_code == 202, response.content
    assert queued.call_args.kwargs["args"][1]["import_id"] == import_id
    bad = _api(world["supply"]).post(_url(world, f"parse-request-file/{spec.pk}/?import_id=nope"))
    assert bad.status_code == 400 and bad.json() == {"detail": "IMPORT_ID_INVALID"}


def test_a_repeat_while_running_returns_the_import_of_the_running_job_and_state_shows_it(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    first_import = str(uuid.uuid4())
    url = f"parse-request-file/{spec.pk}/"

    with (
        mock.patch("sourcing.ai_jobs.run_ai_job.apply_async"),
        mock.patch("celery.result.AsyncResult.ready", return_value=False),
    ):
        first = _api(world["supply"]).post(_url(world, f"{url}?import_id={first_import}"))
        state = _api(world["supply"]).get(_url(world, url))
        second = _api(world["supply"]).post(_url(world, f"{url}?import_id={uuid.uuid4()}"))

    assert first.status_code == 202, first.content
    assert state.json() == {"running": True, "task_id": first.json()["task_id"], "import_id": first_import}
    assert second.json()["running"] is True
    assert second.json()["import_id"] == first_import  # второе окно получает живой импорт, а не новый


def test_state_of_a_finished_or_unknown_parse_is_not_running(world, settings):
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())

    response = _api(world["supply"]).get(_url(world, f"parse-request-file/{spec.pk}/"))

    assert response.status_code == 200
    assert response.json() == {"running": False, "task_id": None, "import_id": None}


def test_a_failed_enqueue_releases_the_claim(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    from crm.services import calculation

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async", side_effect=OperationalError("queue down")):
        response = _post(world, spec.pk)

    assert response.status_code == 500
    key = calculation._parse_request_file_key(world["deal"].pk, spec.pk, world["supply"])
    assert cache.get(key) is None


def test_state_after_the_job_finished_still_returns_the_last_job_and_its_import(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    import_id = str(uuid.uuid4())
    url = f"parse-request-file/{spec.pk}/"

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async"):
        first = _api(world["supply"]).post(_url(world, f"{url}?import_id={import_id}"))
    with mock.patch("celery.result.AsyncResult.ready", return_value=True):
        state = _api(world["supply"]).get(_url(world, url))

    assert state.json() == {"running": False, "task_id": first.json()["task_id"], "import_id": import_id}
    from crm.services import calculation

    assert calculation._PARSE_RUNNING_SECONDS == 24 * 3600
