"""Фоновые задачи слоя ИИ ERP, не относящиеся к `sourcing.run_ai_job`: чтение файла импорта (ADR-0034 §8, ИМП-1б)."""

from __future__ import annotations

import logging
import uuid

from celery import shared_task
from django.core.cache import cache
from integration.services.eds_files import EdsFileUnavailable

logger = logging.getLogger(__name__)

#: Сеть и EDS недоступны — повторы с нарастающей паузой; после них импорт «Не прочитан» (файл недоступен).
RETRY_DELAYS_S = (30, 120, 600)


@shared_task(bind=True, name="ai.parse_import", queue="ai", max_retries=len(RETRY_DELAYS_S), time_limit=900)
def parse_import(self, import_id: str) -> bool:
    """Прочитать файл импорта и опубликовать `erp.import.parsed`. Платные вызовы модели внутри не повторяются:
    повторяется только чтение файла у EDS, до вызова модели."""
    from ai.services import imports

    key = uuid.UUID(import_id)
    try:
        return imports.run_parse(key)
    except EdsFileUnavailable as exc:
        if self.request.retries >= self.max_retries:
            logger.warning("import %s: EDS file unavailable after retries: %s", import_id, exc)
            return imports.mark_unreadable(key, "file_unavailable")
        raise self.retry(exc=exc, countdown=RETRY_DELAYS_S[self.request.retries]) from exc


@shared_task(
    bind=True,
    name="ai.import_job",
    time_limit=1800,
    soft_time_limit=1700,
    # Воркер перезапущен посреди работы (каждая выкладка): сообщение не теряется, а выдаётся снова. Применение атомарно и
    # идемпотентно под блокировкой черновика — повтор вторую запись не создаёт.
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_import_job(self, kind: str, import_id: str, user_id: int, expected_type: str | None = None) -> dict:
    """Проверка или применение прайса окна импорта вне запроса (`ai.services.import_jobs`): итог читает опрос окна.
    Ход отмечается сразу и раз в `BEAT_EVERY` секунд — по нему опрос отличает идущую работу от потерянной."""
    import threading

    from ai.services import import_jobs
    from django.contrib.auth import get_user_model

    # `request` у Celery свой на поток: идентификатор берём здесь и передаём в поток явно.
    task_id = self.request.id
    stop = threading.Event()

    tally = import_jobs.Progress()
    import_jobs.beat(self, task_id)
    pulser = threading.Thread(
        target=import_jobs.pulse_loop,
        args=(self, task_id, tally, stop, import_jobs.BEAT_EVERY),
        name="import-job-pulse",
        daemon=True,
    )
    pulser.start()
    try:
        user = get_user_model().objects.get(pk=user_id)
        return import_jobs.run(kind, uuid.UUID(import_id), user, task=self, tally=tally, expected_type=expected_type)
    finally:
        # Поток остановлен до возврата итога: последняя отметка не ляжет поверх SUCCESS/FAILURE.
        stop.set()
        pulser.join(timeout=import_jobs.BEAT_EVERY)


@shared_task(name="ai.import_matches", time_limit=900)
def import_matches(import_id: str) -> int:
    """Досчитать у строк прайса подбор «Похоже» и «уже есть» (`ai.services.review.fill_matches`): окно проверки его не
    считает, а только читает — импорт, разобранный до этого механизма, получает подбор отсюда."""
    from ai.services import import_jobs, review

    try:
        return review.fill_matches(uuid.UUID(import_id))
    finally:
        cache.delete(import_jobs.matches_key(import_id))
