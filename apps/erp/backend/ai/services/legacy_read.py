"""Итог чтения файла прежним входом Платформы → реестр импортов EDS (ИМП-1б-2).

«Проверить» прайс и «Разобрать заявку» читает ERP; пока импорт реестра `legacy:…` без итога, он «Разбирается».
`report_result` по итогу задания публикует `erp.import.parsed`: файл прочитан — «Ждёт проверки», отказ
(`NAME_COLUMN_NOT_FOUND`, `AI_EXTRACT_FAILED`, …) — «Не прочитан» с причиной. Автор запроса едет в событии:
EDS принимает итог только от автора импорта, чужой `import_id` в запросе к ERP чужой импорт не меняет.
"""

from __future__ import annotations

import logging

from .import_applied import crm_user_id_of
from .imports import legacy_read_failure, report_legacy_read

logger = logging.getLogger(__name__)


def is_registry_owned(import_id) -> bool:
    """У импорта есть собственный черновик ERP (`ImportDraft`): его читает приёмник `eds.import.registered`, а не запрос
    сотрудника. Такой `import_id` в запросе «Проверить» / «Разобрать заявку» недопустим: итог чужого импорта (почта,
    Кабинет, реестр) этим запросом менять нельзя."""
    from ..models import ImportDraft

    return ImportDraft.objects.filter(import_id=import_id).exists()


def report_result(import_id, actor_id, result) -> None:
    """Опубликовать итог чтения. Сбой публикации не роняет само задание: проверка прайса и разбор заявки важнее."""
    if is_registry_owned(import_id):
        logger.warning("import %s: legacy read report refused, the import is read by the registry parser", import_id)
        return
    try:
        report_legacy_read(import_id, crm_user_id_of(actor_id), legacy_read_failure(result))
    except Exception:  # noqa: BLE001 — реестр вторичен: ответ задания не должен пропасть из-за шины
        logger.exception("import %s: legacy read report failed", import_id)


def report_failure(import_id, actor_id) -> None:
    """Задание упало исключением: «Не прочитан» (`read_failed`), а не вечное «Разбирается»."""
    report_result(import_id, actor_id, {"error": "read_failed"})
