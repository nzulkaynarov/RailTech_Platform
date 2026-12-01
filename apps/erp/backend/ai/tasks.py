"""Фоновые задачи слоя ИИ ERP, не относящиеся к `sourcing.run_ai_job`: чтение файла импорта (ADR-0034 §8, ИМП-1б)."""

from __future__ import annotations

import logging
import uuid

from celery import shared_task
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
