"""Фоновые проверка и применение прайса окна импорта (ADR-0034 §3; IMPORT-PRICE-PARITY).

Длинный прайс не укладывается в таймаут запроса Платформы: «Проверить» и «Создать» идут задачей Celery тем же
механизмом, что прежний вход прайса, — строка `ImportTask` (владелец для опроса) и `sourcing/import-status/<task_id>/`.
Второго механизма состояния нет, миграций тоже: связь «задача → импорт» несёт сам идентификатор задачи.

* применение — один идентификатор на импорт: повторный запуск, пока первое идёт или уже дало итог, возвращает ту же
  задачу и второй записи не создаёт; после отказа (нет поставщика, сбой) и после потери задачи запуск возможен снова;
* проверка — по идентификатору на каждый запуск, но живой считается последняя: прежняя снимается с очереди, а начатая
  сама выходит при следующей отметке хода (откат пробного прогона), окно показывает только итог последней;
* потерянная задача (воркер перезапущен, очередь не дошла) не висит вечно: задача отмечает ход в хранилище результатов
  Celery (`PROGRESS`: отметка времени и «обработано N из M»), а опрос считает «потерянной» ту, что не началась за
  `START_GRACE` или не давала хода дольше `BEAT_LOST`. Потерянная задача **один раз** ставится в очередь снова с тем же
  идентификатором (окно видит `restarted` — «Продолжаю…»); вторая потеря подряд — отказ `JOB_LOST`, повтор вручную.
  Двойной записи нет: применение идемпотентно под блокировкой черновика, проверка выходит, если появилась более поздняя.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace

from ai.models import ImportDraft, ImportTask
from celery.result import AsyncResult
from django.core.cache import cache
from django.utils import timezone

from core.cache import CacheUnavailable, fail_closed

from . import review
from .review import ReviewError

logger = logging.getLogger(__name__)

KINDS = ("check", "apply")
#: Задача стоит в очереди, но не началась: дольше — считается потерянной.
START_GRACE = timedelta(minutes=5)
#: Ход отмечается раз в `BEAT_EVERY` секунд; без отметки дольше `BEAT_LOST` секунд задача считается потерянной.
BEAT_EVERY = 5
BEAT_LOST = 25
#: Автоперезапуск потерянной задачи: один раз на запуск; второй опрос в эти секунды ещё видит прежнюю потерю.
RESTART_SETTLE = 10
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


def _progress_of(result) -> dict | None:
    info = result.info if result.state == "PROGRESS" and isinstance(result.info, dict) else {}
    done, total = info.get("done"), info.get("total")
    if isinstance(done, int) and isinstance(total, int) and total > 0:
        return {"done": min(done, total), "total": total}
    return None


#: Сколько хранится тип, с которым работа поставлена (нужен автоперезапуску потерянной задачи).
RESTART_TYPE_TTL = 24 * 3600


def restart_if_lost(task_id: str) -> bool | None:
    """Потерянную задачу — в очередь снова, один раз. `True` — перезапущена только что или идёт перезапуск; `False` —
    уже перезапускалась и снова потеряна (отказ); `None` — работа не потеряна."""
    if not lost(task_id):
        return None
    key = f"import-restart:{task_id}"
    now = time.time()
    try:
        with (
            fail_closed()
        ):  # без кэша «уже перезапускали» не проверить: отказ с повтором вручную, а не перезапуск каждый опрос
            if not cache.add(key, now, timeout=3600):
                started = cache.get(key)
                return bool(started and now - float(started) < RESTART_SETTLE)
    except CacheUnavailable:
        logger.warning("import job %s: cache unavailable, not restarting", task_id)
        return False
    row = ImportTask.objects.filter(celery_task_id=task_id).select_related("owner").first()
    if row is None or row.owner_id is None:
        return False
    launched_type = cache.get(f"import-type:{task_id}")
    if launched_type is None:
        return False  # тип запуска неизвестен: перезапуск без него снял бы защиту от смены типа — отказ, запуск вручную
    import_id = uuid.UUID(task_id.removeprefix("import-apply-").removeprefix("import-check-")[:36])
    AsyncResult(task_id).forget()  # прежняя отметка хода не должна снова показать потерю
    ImportTask.objects.filter(pk=row.pk).update(created_at=timezone.now())
    from ai.tasks import run_import_job

    run_import_job.apply_async(
        args=[kind_of(task_id), str(import_id), row.owner_id, launched_type or None], task_id=task_id
    )
    return True


def status_of(task_id: str) -> dict:
    """Состояние работы для опроса окна: как `import-status`, плюс `progress` («обработано N из M»), `restarted`
    (потерянная задача запущена снова) и отказ `JOB_LOST`, если потеряна и после перезапуска."""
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
    restarted = restart_if_lost(task_id)
    if restarted is False:
        answer = {"status": "error", "kind": kind, "message": LOST}
        return {"task_id": task_id, "status": "FAILURE", "result": answer}
    if restarted:
        return {"task_id": task_id, "status": "PENDING", "result": None, "progress": None, "restarted": True}
    return {
        "task_id": task_id,
        "status": result.status,
        "result": None,
        "progress": _progress_of(result),
        "restarted": bool(cache.get(f"import-restart:{task_id}")),
    }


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


class Progress:
    """«Обработано N из M» работы: пишет тело задачи, читает отметка хода (в том числе из потока-метронома)."""

    def __init__(self) -> None:
        self.done: int | None = None
        self.total: int | None = None

    def set(self, done: int, total: int) -> None:
        self.done, self.total = done, total


def beat(task, task_id: str | None = None, progress: Progress | None = None) -> None:
    """Отметка хода в хранилище результатов. `task_id` обязателен из чужого потока: у Celery `request` свой на поток, в
    новом потоке `request.id` пуст и отметка легла бы в «никуда»."""
    meta: dict = {"beat": time.time()}
    if progress is not None and progress.total:
        meta.update(done=progress.done, total=progress.total)
    task.update_state(task_id=task_id or task.request.id, state="PROGRESS", meta=meta)


def pulse_loop(task, task_id: str, tally: Progress, stop, every: float = BEAT_EVERY) -> None:
    """Метроном хода: отметка раз в `every` секунд до `stop`. Сбой одной отметки (хранилище результатов моргнуло) пишется
    в журнал и поток живёт дальше: иначе живую задачу объявили бы потерянной и запустили вторую рядом."""
    while not stop.wait(every):
        try:
            beat(task, task_id, tally)
        except Exception:  # noqa: BLE001 — одна пропущенная отметка не должна гасить метроном
            logger.exception("import job %s: beat failed", task_id)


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


TYPE_CHANGED = "type_changed"


def refusal(kind: str, import_id: uuid.UUID, user, expected_type: str | None) -> str | None:
    """Работа начинается с проверки по базе: тип черновика тот, с которым её запустили, и у запустившего есть право на этот
    тип. Тип можно сменить между постановкой в очередь и началом работы — запись по новому типу чужого права не получает.
    """
    from ai import views_imports as rights

    draft = ImportDraft.objects.filter(import_id=import_id).first()
    if draft is None:
        return None  # «импорт не найден» скажет сама проверка или запись
    current = review.effective_type(draft)
    if expected_type is not None and current != expected_type:
        return TYPE_CHANGED
    needed = rights.TYPE_PERMISSIONS.get(current or "")
    if current == review.PRICE_LIST_TYPE and kind != "apply":
        return None  # проверка прайса — как у окна: цены поставщика проверяются при запуске
    if needed is not None and not rights._holds(user, needed):
        return "ROLE_NOT_PERMITTED"
    return None


def run(
    kind: str,
    import_id: uuid.UUID,
    user,
    *,
    task=None,
    tally: Progress | None = None,
    expected_type: str | None = None,
) -> dict:
    """Тело задачи: итог для опроса. Отказ по правилам — `{"status": "error", "message": код}`: ничего не записано
    (применение атомарно), неожиданный сбой остаётся сбоем задачи. `task` — задача Celery: у неё ход и «я ещё последняя».
    """
    task_id = getattr(getattr(task, "request", None), "id", None)
    tally = tally if tally is not None else Progress()

    def progress(done, total):
        tally.set(done, total)
        if task is not None:
            beat(task, task_id, tally)
        if kind == "check" and task_id and not is_latest_check(import_id, task_id):
            raise Superseded

    denied = refusal(kind, import_id, user, expected_type)
    if denied is not None:
        return {"status": "error", "kind": kind, "message": denied}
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


def enqueue(kind: str, import_id: uuid.UUID, user, expected_type: str | None = None) -> str:
    """`expected_type` — тип, с которым работа поставлена: если к её началу в базе другой, записи не будет."""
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
            cache.delete(f"import-restart:{task_id}")  # запуск вручную после отказа: автоперезапуск снова один
    else:
        task_id = f"import-check-{import_id}-{uuid.uuid4().hex[:8]}"
        ImportTask.objects.create(celery_task_id=task_id, owner=user, task_type="CATALOG_IMPORT")
        key = f"import-check:{import_id}"
        previous = cache.get(key)
        cache.set(key, task_id, timeout=3600)
        if previous:
            AsyncResult(previous).revoke()  # не начатую снимает; начатая выходит сама (`is_latest_check`)
    cache.set(f"import-type:{task_id}", expected_type or "", timeout=RESTART_TYPE_TTL)  # для автоперезапуска
    run_import_job.apply_async(args=[kind, str(import_id), user.pk, expected_type], task_id=task_id)
    return task_id


#: Подбор считает одна фоновая задача на импорт; метка снимается в конце, а при потере задачи гаснет сама.
MATCHES_LOCK = 1000


def matches_key(import_id) -> str:
    return f"import-matches:{import_id}"


def ensure_matches(import_id: uuid.UUID) -> None:
    """Поставить в очередь подбор «Похоже» для прайса, у строк которого его нет. Один подбор на импорт: пока идёт, повтор
    (разбор, чтение окна, проверка) его не дублирует."""
    from ai.tasks import import_matches

    if cache.add(matches_key(import_id), 1, timeout=MATCHES_LOCK):
        try:
            import_matches.delay(str(import_id))
        except Exception:  # noqa: BLE001 — очередь недоступна: окно читается и без подбора
            cache.delete(matches_key(import_id))
