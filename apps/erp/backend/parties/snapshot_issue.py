"""Разовая выдача снимков существующих людей после выкладки PTY-16, срез 2 (без ручной команды на проде).

Миграция `parties.0052` людей связала, но событий не публиковала. Публиковать из миграции нельзя: `deploy.sh` гоняет миграции
при ещё работающем СТАРОМ стеке, получатели события определяются при раскладке outbox, а у старого образа ERP подписки CRM
на `erp.person.upserted.v1` нет — снимки легли бы без получателя. Поэтому выдачу делает задача Celery `parties.issue_person_snapshots`
нового ERP по расписанию Beat: нет отметки «выдано» — публикует все снимки пачками (`persons.publish_all_snapshots`, путь команды
`publish_person_snapshots`) и ставит отметку; есть отметка — ничего не делает. Старый worker этой задачи не знает, поэтому
гонки со старой раскладкой нет: задача стартует только когда поднялись новый Beat и новый worker.

Отметка — файл в приватном хранилище (`get_private_storage`): переживает рестарты и пересборку Redis, без новой таблицы и
миграции. Блокировка `cache.add` с TTL не даёт двум запускам публиковать одновременно (кэш при отказе открыт — тогда худший
исход двойная выдача: подписчик отбрасывает снимок не новее применённого). Отметка ставится только если ни один снимок не отклонён.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict

from django.core.cache import cache
from django.utils import timezone

from core.storage import get_private_storage

logger = logging.getLogger(__name__)

MARK_PATH = "system/person_snapshots_issued.json"
LOCK_KEY = "erp:person_snapshots_issue_lock"
LOCK_TTL_S = 900


def _storage():
    return get_private_storage()


def is_issued() -> bool:
    return _storage().exists(MARK_PATH)


def _mark(published: int) -> None:
    from django.core.files.base import ContentFile

    body = json.dumps({"issued_at": timezone.now().isoformat(), "published": published})
    _storage().save(MARK_PATH, ContentFile(body.encode("utf-8")))


def issue_once() -> Dict[str, Any]:
    """Выдать снимки, если ещё не выдавались; `{"status": "issued"|"already_issued"|"busy"|"incomplete", ...}`."""
    from parties.persons import publish_all_snapshots

    if is_issued():
        return {"status": "already_issued"}
    if not cache.add(LOCK_KEY, 1, LOCK_TTL_S):
        return {"status": "busy"}
    try:
        if is_issued():  # другой запуск успел между проверкой и блокировкой
            return {"status": "already_issued"}
        published, failed = publish_all_snapshots()
        if failed:
            logger.error("person_snapshots_issue_incomplete", extra={"published": published, "failed": failed})
            return {"status": "incomplete", "published": published, "failed": failed}
        _mark(published)
        return {"status": "issued", "published": published}
    finally:
        cache.delete(LOCK_KEY)
