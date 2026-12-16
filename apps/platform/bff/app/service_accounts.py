"""Служебные учётные записи (ДОСТ-1п) среди сотрудников ERP — ЕДИНСТВЕННОЕ место, где это решается.

Признак `is_service` ведёт только CRM; в ERP человек приходит как обычный сотрудник и по
сопоставлению `crm_user_id`. Поэтому Платформа сама не предлагает служебную запись там, где человека
назначают ответственным, и отказывает в записи, если назвали её. CRM недоступна — ответа «можно»
нет: запись отклоняется.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.clients.crm_users import CrmUsers
from app.errors import PlatformError


async def service_crm_ids(authed: Any) -> frozenset[int]:
    """Id служебных записей в CRM (узкий маршрут `team/service-ids`: открыт любому
    сотруднику, в отличие от списка пользователей). Ошибка CRM не глотается: без списка
    решить нельзя."""
    return frozenset(int(i) for i in await CrmUsers(authed.call).service_ids())


def is_service_person(row: Mapping[str, Any], service_ids: Iterable[int]) -> bool:
    crm_id = row.get("crm_user_id")
    return isinstance(crm_id, int) and crm_id in set(service_ids)


def without_service(
    rows: Iterable[Mapping[str, Any]], service_ids: Iterable[int]
) -> list[Mapping[str, Any]]:
    ids = frozenset(service_ids)
    return [row for row in rows if not is_service_person(row, ids)]


def service_refusal(field: str) -> PlatformError:
    return PlatformError(
        "VALIDATION_FAILED",
        "Служебную учётную запись назначить нельзя.",
        status_code=422,
        details={"fields": [field], "reason": "service_account"},
    )
