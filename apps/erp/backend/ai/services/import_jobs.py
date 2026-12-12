"""Фоновые проверка и применение прайса окна импорта (ADR-0034 §3; IMPORT-PRICE-PARITY).

Длинный прайс не укладывается в таймаут запроса Платформы: «Проверить» и «Создать» идут задачей Celery тем же
механизмом, что прежний вход прайса, — строка `ImportTask` (владелец для опроса) и `sourcing/import-status/<task_id>/`.
Второго механизма состояния нет, миграций тоже: связь «задача → импорт» несёт сам идентификатор задачи.

* применение — один идентификатор на импорт: повторный запуск, пока первое идёт или уже дало итог, возвращает ту же
  задачу и второй записи не создаёт; после отказа (нет поставщика, сбой) запуск возможен снова;
* проверка — по идентификатору на каждый запуск, но живой считается последняя: прежняя снимается с очереди, а окно
  показывает только итог последней.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

from celery.result import AsyncResult
from django.core.cache import cache
from django.utils import timezone

from ai.models import ImportDraft, ImportTask

from . import review
from .review import ReviewError

KINDS = ("check", "apply")
#: Дольше лимита задачи (1800 с): строка без живой задачи считается брошенной, запуск возможен снова.
STUCK_AFTER = timedelta(minutes=35)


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


def run(kind: str, import_id: uuid.UUID, user) -> dict:
    """Тело задачи: итог для опроса. Отказ по правилам — `{"status": "error", "message": код}`: ничего не записано
    (применение атомарно), неожиданный сбой остаётся сбоем задачи."""
    try:
        if kind == "check":
            payload = review.check(import_id, user, resolve_supplier=_resolver(user))
        else:
            result = review.apply(import_id, user, resolve_supplier=_resolver(user))
            payload = {"state": ImportDraft.STATE_APPLIED, "result": result}
    except ReviewError as exc:
        return {"status": "error", "kind": kind, "message": exc.code}
    return {"status": "success", "kind": kind, "payload": payload}


def _already_running_or_done(task_id: str) -> bool:
    result = AsyncResult(task_id)
    if not result.ready():
        return True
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
            if timezone.now() - row.created_at < STUCK_AFTER and _already_running_or_done(task_id):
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
            AsyncResult(previous).revoke()
    run_import_job.apply_async(args=[kind, str(import_id), user.pk], task_id=task_id)
    return task_id
