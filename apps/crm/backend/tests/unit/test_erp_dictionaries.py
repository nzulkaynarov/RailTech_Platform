"""Клиент справочника причин закрытия ERP и его кэш в CRM (DM-CLOSE-REASONS-1)."""

import pytest
import respx

from app.config import Settings
from app.domain.close_reasons import CloseReason
from app.domain.errors import ConflictError, Reason, UpstreamUnavailableError
from app.integrations.erp_dictionaries import HttpxErpDictionaryClient, parse_close_reason
from app.security.secrets_store import SecretsStore
from app.services.close_reasons import CloseReasonsService

BASE = "https://erp.internal"
URL = f"{BASE}/api/integration/v1/dictionaries/close-reasons"
ROW = {
    "code": "PRICE",
    "name": {"ru": "Дорого", "uz": "Qimmat", "en": "Too expensive"},
    "sort_order": 110,
    "is_active": True,
    "applies_to_request": False,
    "applies_to_lead": True,
    "requires_comment": False,
}


class _Store(SecretsStore):
    def __init__(self) -> None:
        super().__init__(None, None)  # type: ignore[arg-type]

    @property
    def enabled(self) -> bool:
        return False


def _client() -> HttpxErpDictionaryClient:
    return HttpxErpDictionaryClient(_Store(), Settings(erp_base_url=BASE, erp_service_token="t"))


async def test_reads_the_dictionary_with_the_service_token_and_skips_bad_rows() -> None:
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(URL).respond(
            200, json=[ROW, {"code": ""}, "junk", {**ROW, "code": "X", "name": 1}]
        )
        reasons = await _client().close_reasons()
    assert route.calls.last.request.headers["Authorization"] == "Bearer t"
    assert [r.code for r in reasons] == ["PRICE"]
    assert (reasons[0].name_uz, reasons[0].applies_to_lead, reasons[0].applies_to_request) == (
        "Qimmat",
        True,
        False,
    )


def test_tolerant_reader_defaults_for_missing_flags() -> None:
    reason = parse_close_reason({"code": " OTHER ", "name": {"ru": "Другое"}})
    assert reason is not None
    assert (reason.code, reason.is_active, reason.applies_to_lead, reason.applies_to_request) == (
        "OTHER",
        True,
        False,
        True,
    )


@pytest.mark.parametrize(
    ("status", "error"), [(500, UpstreamUnavailableError), (404, UpstreamUnavailableError)]
)
async def test_erp_failures_become_upstream_errors(status: int, error: type[Exception]) -> None:
    with respx.mock() as mock:
        mock.get(URL).respond(status)
        with pytest.raises(error):
            await _client().close_reasons()


async def test_non_list_body_is_a_bad_response() -> None:
    with respx.mock() as mock:
        mock.get(URL).respond(200, json={"results": []})
        with pytest.raises(UpstreamUnavailableError):
            await _client().close_reasons()


class _Source:
    """Источник с очередью ответов: значение — список, исключение — сбой."""

    def __init__(self, *answers: list[CloseReason] | Exception) -> None:
        self.answers = list(answers)
        self.calls = 0

    async def close_reasons(self) -> list[CloseReason]:
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


R1 = [CloseReason(code="PRICE", name_ru="Дорого", name_uz="", name_en="", applies_to_lead=True)]
R2 = [CloseReason(code="NO_BUDGET", name_ru="Нет бюджета", name_uz="", name_en="")]


async def test_cache_lives_for_ttl_then_rereads() -> None:
    now = [0.0]
    source = _Source(R1, R2)
    service = CloseReasonsService(source, ttl_s=60, clock=lambda: now[0])
    assert await service.get() == R1
    now[0] = 59
    assert await service.get() == R1
    assert source.calls == 1
    now[0] = 61
    assert await service.get() == R2
    assert source.calls == 2


async def test_erp_down_keeps_the_last_known_list_but_without_cache_it_fails() -> None:
    now = [0.0]
    down = UpstreamUnavailableError("down", reason=Reason.ERP_UNAVAILABLE)
    service = CloseReasonsService(_Source(down, down, R1, down), ttl_s=60, clock=lambda: now[0])
    with pytest.raises(UpstreamUnavailableError):
        await service.get()
    assert await service.get_or_empty() == []  # показ подписи не падает
    assert await service.get() == R1
    now[0] = 100
    assert await service.get() == R1  # устаревшее значение лучше сбоя


async def test_connector_not_configured_means_an_empty_dictionary() -> None:
    off = ConflictError("not configured", reason=Reason.ERP_NOT_CONFIGURED)
    service = CloseReasonsService(_Source(off))
    assert await service.get() == []


async def test_other_conflicts_are_not_swallowed() -> None:
    other = ConflictError("x", reason=Reason.ERP_UNAUTHORIZED)
    with pytest.raises(ConflictError):
        await CloseReasonsService(_Source(other)).get()
