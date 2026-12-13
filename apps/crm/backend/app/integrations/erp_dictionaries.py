"""Клиент ERP для справочников CRM (DM-CLOSE-REASONS-1): `GET /dictionaries/close-reasons`.

Только чтение по публичному API интеграции (ORCHESTRATOR §3 п. 14); адрес и токен — из
коннектора «ERP» (`ErpIntegrationHttp`). Справочник один, в ERP (REF-08); у CRM — короткий кэш.
"""

from typing import Any, Protocol

from app.domain.close_reasons import CloseReason
from app.domain.errors import Reason, UpstreamUnavailableError
from app.domain.staff_positions import StaffPosition, parse_staff_position
from app.integrations.erp_http import ErpIntegrationHttp, bad_response


class CloseReasonClient(Protocol):
    async def close_reasons(self) -> list[CloseReason]:
        """Все значения справочника причин закрытия (в том числе выключенные)."""
        ...


class ErpDictionaryClient(CloseReasonClient, Protocol):
    async def staff_positions(self) -> list[StaffPosition]:
        """Все должности сотрудников (в том числе выключенные)."""
        ...


def parse_close_reason(row: object) -> CloseReason | None:
    """Строка ответа ERP → значение; негодная строка пропускается (терпимый читатель)."""
    if not isinstance(row, dict):
        return None
    code = row.get("code")
    names: Any = row.get("name")
    if not isinstance(code, str) or not code.strip() or not isinstance(names, dict):
        return None

    def label(lang: str) -> str:
        value = names.get(lang)
        return value if isinstance(value, str) else ""

    return CloseReason(
        code=code.strip(),
        name_ru=label("ru"),
        name_uz=label("uz"),
        name_en=label("en"),
        is_active=row.get("is_active") is not False,
        applies_to_lead=row.get("applies_to_lead") is True,
        applies_to_request=row.get("applies_to_request") is not False,
        requires_comment=row.get("requires_comment") is True,
        sort_order=row["sort_order"] if isinstance(row.get("sort_order"), int) else 0,
    )


class HttpxErpDictionaryClient(ErpIntegrationHttp):
    async def _rows(self, path: str) -> list[Any]:
        response = await self._send("GET", path)
        if response.status_code >= 500:
            raise UpstreamUnavailableError(
                f"erp error: HTTP {response.status_code}", reason=Reason.ERP_UNAVAILABLE
            )
        if response.status_code != 200:
            raise bad_response(response)
        try:
            rows = response.json()
        except ValueError as exc:
            raise bad_response(response) from exc
        if not isinstance(rows, list):
            raise bad_response(response)
        return rows

    async def staff_positions(self) -> list[StaffPosition]:
        parsed = (
            parse_staff_position(row) for row in await self._rows("/dictionaries/staff-positions")
        )
        return [position for position in parsed if position is not None]

    async def close_reasons(self) -> list[CloseReason]:
        response = await self._send("GET", "/dictionaries/close-reasons")
        if response.status_code >= 500:
            raise UpstreamUnavailableError(
                f"erp error: HTTP {response.status_code}", reason=Reason.ERP_UNAVAILABLE
            )
        if response.status_code != 200:
            raise bad_response(response)
        try:
            rows = response.json()
        except ValueError as exc:
            raise bad_response(response) from exc
        if not isinstance(rows, list):
            raise bad_response(response)
        parsed = (parse_close_reason(row) for row in rows)
        return [reason for reason in parsed if reason is not None]
