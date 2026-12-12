"""Фоновые проверка и применение прайса окна импорта (ADR-0034 §3; IMPORT-PRICE-PARITY).

Длинный прайс не укладывается в таймаут запроса Платформы: «Проверить» и «Создать» идут задачей Celery тем же
механизмом, что прежний вход прайса, — строка `ImportTask` (владелец для опроса) и `sourcing/import-status/<task_id>/`.
Второго механизма состояния нет, миграций тоже: связь «задача → импорт» несёт сам идентификатор задачи.

* применение — один идентификатор на импорт: повторный запуск, пока первое идёт или уже дало итог, возвращает ту же
  задачу и второй записи не создаёт; после отказа (нет поставщика, сбой) и после потери задачи запуск возможен снова;
* проверка — по идентификатору на каждый запуск, но живой считается последняя: прежняя снимается с очереди, а начатая
  сама выходит при следующей отметке хода (откат пробного прогона), окно показывает только итог последней;
* потерянная задача (воркер перезапущен, очередь не дошла) не висит вечно: задача отмечает ход в хранилище результатов
  Celery (`PROGRESS` с отметкой времени), а опрос считает «потерянной» ту, что не началась за `START_GRACE` или не давала
  хода дольше `BEAT_LOST`; окно получает отказ `JOB_LOST` и повтор возможен сразу.
"""

from __future__ import annotations

import time
import uuid
from datetime import timedelta
from types import SimpleNamespace

from ai.models import ImportDraft, ImportTask
from celery.result import AsyncResult
from django.core.cache import cache
from django.utils import timezone

from . import review
from .review import ReviewError

KINDS = ("check", "apply")
#: Задача стоит в очереди, но не началась: дольше — считается потерянной.
START_GRACE = timedelta(minutes=5)
#: Ход отмечается раз в `BEAT_EVERY` секунд; без отметки дольше `BEAT_LOST` секунд задача считается потерянной.
BEAT_EVERY = 15
BEAT_LOST = 90
LOST = "JOB_LOST"
SUPERSEDED = "SUPERSEDED"


class Superseded(Exception):
    """Запущена более поздняя проверка этого импорта: эта выходит, пробный прогон откатывается."""


def kind_of(task_id: str) -> str:
    return "apply" if task_id.startswith("import-apply-") else "check"


def lost(task_id: str) -> bool:
    """Задача без итога, которая не началась вовремя или перестала отмечать ход."""
    result = AsyncResult(task_id)
    if result.ready():
        return False
    if result.state == "PROGRESS":
        beat = (result.info or {}).get("beat") if isinstance(result.info, dict) else None
        return beat is None or time.time() - float(beat) > BEAT_LOST
    row = ImportTask.objects.filter(celery_task_id=task_id).first()
    return row is None or timezone.now() - row.created_at > START_GRACE


def status_of(task_id: str) -> dict:
    """Состояние работы для опроса окна: как `import-status`, плюс отказ `JOB_LOST` для потерянной задачи."""
    result = AsyncResult(task_id)
    kind = kind_of(task_id)
    if result.ready():
        raw = result.result
        if result.state == "REVOKED":
            answer = {"status": "error", "kind": kind, "message": SUPERSEDED}
        elif result.failed() or not isinstance(raw, dict):
            answer = {"status": "error", "kind": kind, "message": "IMPORT_FAILED"}
        else:
            answer = raw
        return {"task_id": task_id, "status": result.status, "result": answer}
    if lost(task_id):
        answer = {"status": "error", "kind": kind, "message": LOST}
        return {"task_id": task_id, "status": "FAILURE", "result": answer}
    return {"task_id": task_id, "status": result.status, "result": None}


def apply_in_progress(import_id: uuid.UUID) -> bool:
    """Идёт ли сейчас запись этого импорта: правка в это время ждала бы блокировку черновика — отвечаем отказом сразу."""
    task_id = f"import-apply-{import_id}"
    if not ImportTask.objects.filter(celery_task_id=task_id).exists():
        return False
    try:
        return not AsyncResult(task_id).ready() and not lost(task_id)
    except Exception:  # noqa: BLE001 — хранилище результатов недоступно: правке не мешаем
        return False


def is_latest_check(import_id: uuid.UUID, task_id: str) -> bool:
    latest = cache.get(f"import-check:{import_id}")
    return latest is None or latest == task_id


def beat(task, task_id: str | None = None) -> None:
    """Отметка хода в хранилище результатов. `task_id` обязателен из чужого потока: у Celery `request` свой на поток, в
    новом потоке `request.id` пуст и отметка легла бы в «никуда»."""
    task.update_state(task_id=task_id or task.request.id, state="PROGRESS", meta={"beat": time.time()})


def supplier_options(user, supplier_company_id):
    """Проверка поставщика тем же правилом, что у загрузки прайса: `(options, error_response)`."""
    from sourcing.views_imports import _resolve_supplier

    shim = SimpleNamespace(user=user, data={"supplier_company_id": str(supplier_company_id or "")}, query_params={})
    return _resolve_supplier(shim)


def _resolver(user):
    def resolve_supplier(header: dict) -> dict:
        if not header.get("supplier_company_id"):
            raise ReviewError("SUPPLIER_REQUIRED", 422)
        options, error = supplier_options(user, header.get("supplier_company_id"))
        if error is not None:
            raise ReviewError(error.data["detail"], error.status_code)
        if not options.get("supplier_company_id"):
            raise ReviewError("SUPPLIER_REQUIRED", 422)
        return options

    return resolve_supplier


def run(kind: str, import_id: uuid.UUID, user, *, task=None) -> dict:
    """Тело задачи: итог для опроса. Отказ по правилам — `{"status": "error", "message": код}`: ничего не записано
    (применение атомарно), неожиданный сбой остаётся сбоем задачи. `task` — задача Celery: у неё ход и «я ещё последняя».
    """
    task_id = getattr(getattr(task, "request", None), "id", None)

    def progress(done, total):
        if task is not None:
            beat(task, task_id)
        if kind == "check" and task_id and not is_latest_check(import_id, task_id):
            raise Superseded

    try:
        if kind == "check":
            if task_id and not is_latest_check(import_id, task_id):
                return {"status": "error", "kind": kind, "message": SUPERSEDED}
            payload = review.check(import_id, user, resolve_supplier=_resolver(user), progress=progress)
        else:
            result = review.apply(import_id, user, resolve_supplier=_resolver(user), progress=progress)
            payload = {"state": ImportDraft.STATE_APPLIED, "result": result}
    except Superseded:
        return {"status": "error", "kind": kind, "message": SUPERSEDED}
    except ReviewError as exc:
        return {"status": "error", "kind": kind, "message": exc.code}
    return {"status": "success", "kind": kind, "payload": payload}


def _already_running_or_done(task_id: str) -> bool:
    result = AsyncResult(task_id)
    if not result.ready():
        return not lost(task_id)
    if result.failed():
        return False
    value = result.result
    return not (isinstance(value, dict) and value.get("status") == "error")


def enqueue(kind: str, import_id: uuid.UUID, user) -> str:
    from ai.tasks import run_import_job

    if kind == "apply":
        task_id = f"import-apply-{import_id}"
        row, created = ImportTask.objects.get_or_create(
            celery_task_id=task_id, defaults={"owner": user, "task_type": "CATALOG_IMPORT"}
        )
        if not created:
            if _already_running_or_done(task_id):
                ImportTask.objects.filter(pk=row.pk).update(owner=user)
                return task_id
            ImportTask.objects.filter(pk=row.pk).update(owner=user, created_at=timezone.now())
    else:
        task_id = f"import-check-{import_id}-{uuid.uuid4().hex[:8]}"
        ImportTask.objects.create(celery_task_id=task_id, owner=user, task_type="CATALOG_IMPORT")
        key = f"import-check:{import_id}"
        previous = cache.get(key)
        cache.set(key, task_id, timeout=3600)
        if previous:
            AsyncResult(previous).revoke()  # не начатую снимает; начатая выходит сама (`is_latest_check`)
    run_import_job.apply_async(args=[kind, str(import_id), user.pk], task_id=task_id)
    return task_id
