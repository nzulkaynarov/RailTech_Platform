"""Чтение каталога архива WAL для строки «Архив WAL» (W15-H8b, B-004).

CRM читает только список объектов бакета `wal` (ключ сервиса `crm` — чтение): имена и время
последней записи, содержимое зашифровано и не нужно. Сегменты в `wal_005/` названы возрастающими
номерами, поэтому следующая проверка просит у хранилища лишь ключи позже уже виденного
(`StartAfter`): в минуту — один дешёвый запрос, а не листинг двух десятков тысяч объектов. Первая
проверка читает всё. Базовые копии (`basebackups_005/*_backup_stop_sentinel.json`) перечитываются
раз в 15 минут.

Первая проверка не читает всё сразу: каталог в десятки тысяч ключей листится дольше таймаута
проверки. За проверку читается не больше `BATCH_KEYS` ключей, место запоминается, и каталог
дочитывается за несколько проверок; пока он не дочитан, итог — «не проверено», а не сбой.
Запомненное место переживает и сбой чтения (`read` возвращает его же), и таймаут проверки.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Protocol

import structlog

from app.domain.external_infra import WalFacts, is_segment, is_sentinel
from app.domain.external_status import Metric
from app.integrations.s3 import StoredObject

logger = structlog.get_logger(__name__)
KEY_METRIC = "_wal_key"
SEGMENT_AT_METRIC = "_wal_at"
BASE_AT_METRIC = "_wal_base_at"
BASE_READ_METRIC = "_wal_base_read"  # когда каталог базовых копий читали в последний раз
BASE_REFRESH = timedelta(minutes=15)
MEMORY_PREFIX = "_wal_"
# Предел в страницах хранилища (по 1000 ключей), а не во времени: 2000 ключей — 2 страницы,
# по замеру инцидента (~2,2 с на страницу) около 5 с при таймауте проверки 30 с.
BATCH_KEYS = 2000


class Lister(Protocol):
    async def list_objects(
        self, bucket: str, prefix: str = "", start_after: str = "", limit: int = 0
    ) -> list[StoredObject]: ...


def _when(raw: Metric) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def remembered(previous: Mapping[str, Metric]) -> dict[str, Metric]:
    """Служебная память проверки из прошлого результата — чтобы сбой её не стирал."""
    return {k: v for k, v in previous.items() if k.startswith(MEMORY_PREFIX)}


def _newest(objects: list[StoredObject]) -> StoredObject | None:
    return max(objects, key=lambda o: o.key, default=None)


async def read(
    storage: Lister,
    bucket: str,
    prefix: str,
    previous: Mapping[str, Metric],
    *,
    refresh_base: bool,
    now: datetime | None = None,
) -> tuple[WalFacts, dict[str, Metric]]:
    """Факты об архиве и то, что надо запомнить до следующей проверки (служебные метрики)."""
    root = prefix.strip("/")
    last_key = previous.get(KEY_METRIC)
    last_key = last_key if isinstance(last_key, str) else ""
    last_at = _when(previous.get(SEGMENT_AT_METRIC))
    base_at = _when(previous.get(BASE_AT_METRIC))
    base_read = _when(previous.get(BASE_READ_METRIC))
    # Минутный проход не «тяжёлый»: без `now` базовую копию перечитывают только пустую,
    # с `now` — по возрасту прошлого чтения (раз в 15 минут, как в шапке).
    base_due = now is not None and (base_read is None or now - base_read >= BASE_REFRESH)
    catching_up = False
    try:
        listed = await storage.list_objects(bucket, f"{root}/wal_005/", last_key, BATCH_KEYS)
        newest = _newest([o for o in listed if is_segment(o.key)])
        if newest is not None:
            last_at = newest.modified or last_at
            last_key = newest.key
        catching_up = len(listed) >= BATCH_KEYS
        if catching_up:  # продолжать с последнего прочитанного ключа, а не сегмента
            last_key = max(last_key, *(o.key for o in listed))
        if refresh_base or base_at is None or base_due:
            sentinels = [
                o
                for o in await storage.list_objects(bucket, f"{root}/basebackups_005/")
                if is_sentinel(o.key) and o.modified is not None
            ]
            base_at = max((o.modified for o in sentinels if o.modified), default=None)
            base_read = now or base_read
    except Exception as exc:  # noqa: BLE001 — нет бакета или права: «не проверено», не авария
        logger.info("wal_archive_unreadable", error=type(exc).__name__)
        return WalFacts(error=type(exc).__name__), remembered(previous)
    carry: dict[str, Metric] = {
        KEY_METRIC: last_key or None,
        SEGMENT_AT_METRIC: last_at.isoformat() if last_at else None,
        BASE_AT_METRIC: base_at.isoformat() if base_at else None,
        BASE_READ_METRIC: base_read.isoformat() if base_read else None,
    }
    return WalFacts(None, last_at, base_at, catching_up), carry
