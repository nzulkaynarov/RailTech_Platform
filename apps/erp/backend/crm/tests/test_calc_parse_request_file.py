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
    assert state.json() == {
        "running": True,
        "state": "running",
        "task_id": first.json()["task_id"],
        "import_id": first_import,
    }
    assert second.json()["running"] is True
    assert second.json()["import_id"] == first_import  # второе окно получает живой импорт, а не новый


def test_state_of_a_finished_or_unknown_parse_is_not_running(world, settings):
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())

    response = _api(world["supply"]).get(_url(world, f"parse-request-file/{spec.pk}/"))

    assert response.status_code == 200
    assert response.json() == {"running": False, "state": None, "task_id": None, "import_id": None}


def test_a_failed_enqueue_releases_the_claim(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    from crm.services import calculation

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async", side_effect=OperationalError("queue down")):
        response = _post(world, spec.pk)

    assert response.status_code == 500
    key = calculation._parse_request_file_key(world["deal"].pk, spec.pk, world["supply"])
    assert cache.get(key) is None


def _finished(result=None, failed=False, state="SUCCESS"):
    """Задание закончилось: `ready()`, `failed()`, `state` и `result` подменены (в тестах нет брокера и бэкенда)."""
    from celery.result import AsyncResult

    return (
        mock.patch.object(AsyncResult, "ready", return_value=True),
        mock.patch.object(AsyncResult, "failed", return_value=failed),
        mock.patch.object(AsyncResult, "state", new_callable=mock.PropertyMock, return_value=state),
        mock.patch.object(AsyncResult, "result", new_callable=mock.PropertyMock, return_value=result or {}),
    )


def test_state_after_the_job_finished_still_returns_the_last_job_and_its_import(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    import_id = str(uuid.uuid4())
    url = f"parse-request-file/{spec.pk}/"

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async"):
        first = _api(world["supply"]).post(_url(world, f"{url}?import_id={import_id}"))
    ready, failed, st, result = _finished({"lines": []})
    with ready, failed, st, result:
        state = _api(world["supply"]).get(_url(world, url))

    assert state.json() == {
        "running": False,
        "state": "done",
        "task_id": first.json()["task_id"],
        "import_id": import_id,
    }
    from crm.services import calculation

    assert calculation._PARSE_RUNNING_SECONDS == 24 * 3600


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"failed": True}, "failed"),
        ({"result": {"error": "AI_EXTRACT_FAILED"}}, "failed"),
        ({"state": "REVOKED"}, "failed"),  # отброшено воркером по `expires`: не «готово»
    ],
)
def test_state_of_a_failed_job_is_failed_so_it_is_not_handed_out_again(world, settings, kwargs, expected):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    url = f"parse-request-file/{spec.pk}/"
    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async"):
        _api(world["supply"]).post(_url(world, f"{url}?import_id={uuid.uuid4()}"))
    ready, failed, st, result = _finished(**kwargs)
    with ready, failed, st, result:
        state = _api(world["supply"]).get(_url(world, url))
    assert state.json()["state"] == expected and state.json()["running"] is False


def _aged_label(world, spec, *, label_age=0, started_ago=None):
    """Постановить разбор и состарить метку: `label_age` секунд от постановки, `started_ago` - от старта воркера."""
    import time

    from crm.services import calculation
    from sourcing import ai_parse_marks

    url = f"parse-request-file/{spec.pk}/"
    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async"):
        first = _api(world["supply"]).post(_url(world, f"{url}?import_id={uuid.uuid4()}"))
    key = calculation._parse_request_file_key(world["deal"].pk, spec.pk, world["supply"])
    label = cache.get(key)
    label["at"] -= label_age
    cache.set(key, label, timeout=600)
    if started_ago is not None:
        cache.set(ai_parse_marks.started_key(first.json()["task_id"]), time.time() - started_ago, timeout=600)
    return url, first


@pytest.mark.parametrize(
    ("label_age", "started_ago", "expected"),
    [
        (800, None, "running"),  # старше 720 с, но не стартовало: ждёт в очереди
        (800, 5, "running"),  # только что стартовало
        (800, 700, "running"),  # стартовало, предел выполнения ещё не вышел
        (900, 725, "lost"),  # стартовало и не закончилось за предел
        (1800 + 125, None, "lost"),  # не стартовало за срок очереди
    ],
)
def test_the_lost_state_counts_from_the_worker_start_not_from_the_enqueue(
    world, settings, label_age, started_ago, expected
):
    """Настоящий `AsyncResult` задания, которое не готово (без подмены `ready()`)."""
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    url, _first = _aged_label(world, spec, label_age=label_age, started_ago=started_ago)

    state = _api(world["supply"]).get(_url(world, url)).json()

    assert state["state"] == expected
    assert state["running"] is (expected == "running")


def test_a_lost_job_gets_a_new_job_on_the_next_post_and_the_job_has_a_queue_expiry(world, settings):
    from crm.services import calculation

    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
        first = _post(world, spec.pk)
    assert queued.call_args.kwargs["expires"] == calculation.PARSE_QUEUE_WAIT_SECONDS
    key = calculation._parse_request_file_key(world["deal"].pk, spec.pk, world["supply"])
    label = cache.get(key)
    label["at"] -= calculation.PARSE_QUEUE_WAIT_SECONDS + 125
    cache.set(key, label, timeout=600)

    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
        second = _post(world, spec.pk)

    assert second.status_code == 202 and "running" not in second.json()
    assert second.json()["task_id"] != first.json()["task_id"]
    queued.assert_called_once()


def test_the_worker_marks_the_start_of_a_parse_job(world, settings):
    from sourcing import ai_parse_marks, tasks_ai

    with (
        mock.patch.dict(tasks_ai.FEATURE_HANDLERS, {"calc_parse_text": lambda payload: {}}),
        mock.patch("ai.services.jobs.run_traced_job", return_value={}),
    ):
        tasks_ai.run_ai_job.apply(args=["calc_parse_text", {}], task_id="task-started-1")

    assert ai_parse_marks.started_at("task-started-1") is not None


def test_without_redis_a_parse_is_refused_with_503_and_no_paid_job_is_queued(world, settings):
    """Недоступный Redis: метку нельзя ни занять, ни прочитать - 503 `CacheUnavailable`, задание не ставится."""
    from core import cache as rt_cache

    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    settings.CACHES = {
        "default": {
            "BACKEND": "core.cache.ResilientRedisCache",
            "LOCATION": "redis://127.0.0.1:1/0",
            "TIMEOUT": 300,
            "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
        }
    }
    rt_cache._state.update({"down_until": 0.0, "last_log": 0.0, "down": False})
    try:
        with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
            first = _post(world, spec.pk)
            second = _post(world, spec.pk)
            state = _api(world["supply"]).get(_url(world, f"parse-request-file/{spec.pk}/"))
    finally:
        rt_cache._state.update({"down_until": 0.0, "last_log": 0.0, "down": False})

    assert first.status_code == 503 and second.status_code == 503 and state.status_code == 503
    queued.assert_not_called()


def test_the_label_of_one_employee_is_not_seen_by_another(world, settings):
    settings.AI_IMPORT_ENABLED = True
    spec = attach(world["deal"], "заявка.xlsx", _xlsx())
    url = f"parse-request-file/{spec.pk}/"
    other = world["engineer"]
    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async"):
        mine = _api(world["supply"]).post(_url(world, f"{url}?import_id={uuid.uuid4()}"))
    seen = _api(other).get(_url(world, url))
    assert seen.status_code == 200, seen.content
    assert seen.json() == {"running": False, "state": None, "task_id": None, "import_id": None}
    with mock.patch("sourcing.ai_jobs.run_ai_job.apply_async") as queued:
        theirs = _api(other).post(_url(world, url))
    assert theirs.status_code == 202 and "running" not in theirs.json()
    assert theirs.json()["task_id"] != mine.json()["task_id"]
    queued.assert_called_once()  # своё задание, а не чужое


def test_a_label_changed_during_the_replace_is_not_overwritten(world):
    """Замена метки закончившегося задания идёт под блокировкой и не затирает метку, которую успели сменить."""
    from crm.services import calculation

    key = calculation._parse_request_file_key(world["deal"].pk, 1, world["supply"])
    old = {"task": "t-old", "import": None, "at": 0.0}
    cache.set(key, old, timeout=600)
    fresh = {"task": "t-new", "import": None, "at": 9e9}
    from django.core.cache import caches

    backend = caches["default"]
    real_get = backend.get
    calls = {"n": 0}

    def racing_get(name, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:  # второе чтение - внутри блокировки: соседний запрос уже заменил метку
            backend.set(key, fresh, timeout=600)
        return real_get(name, *args, **kwargs)

    with mock.patch.object(backend, "get", side_effect=racing_get):
        claim = calculation.parse_request_file_claim(world["deal"].pk, 1, world["supply"])

    assert claim.busy is True
    assert real_get(key) == fresh
