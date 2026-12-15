"""Метка «задание разбора заявки стартовало» — воркер пишет её при старте, ERP читает, чтобы отличить задание, ждущее
в очереди `ai`, от потерянного (общий кэш Django; запись — по возможности, без неё задание остаётся «ждущим» до `expires`)."""

import time
from typing import Optional

from django.core.cache import cache

#: Срок жизни метки — как у результата задания.
STARTED_TTL_SECONDS = 24 * 3600


def started_key(task_id: str) -> str:
    return f"calc-parse-started:{task_id}"


def mark_started(task_id: str) -> None:
    cache.set(started_key(task_id), time.time(), timeout=STARTED_TTL_SECONDS)


def started_at(task_id: str) -> Optional[float]:
    value = cache.get(started_key(task_id))
    return float(value) if value else None
