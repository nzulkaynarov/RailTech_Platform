"""Клиент справочника причин закрытия ERP и его кэш в CRM (DM-CLOSE-REASONS-1)."""

import asyncio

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


class _Copy:
    """Сохранённая копия в памяти теста."""

    def __init__(self, stored: list[CloseReason] | None = None) -> None:
        self.stored = stored
        self.saved = 0

    async def load(self) -> list[CloseReason] | None:
        return self.stored

    async def save(self, reasons: list[CloseReason]) -> None:
        self.stored, self.saved = reasons, self.saved + 1


DOWN = UpstreamUnavailableError("down", reason=Reason.ERP_UNAVAILABLE)


async def test_erp_down_with_stale_memory_returns_the_last_known_list() -> None:
    now = [0.0]
    service = CloseReasonsService(_Source(R1, DOWN), ttl_s=60, clock=lambda: now[0])
    assert await service.get() == R1
    now[0] = 100
    assert await service.get() == R1  # устаревшее значение лучше сбоя


async def test_empty_memory_and_erp_down_reads_the_saved_copy() -> None:
    copy = _Copy(R1)
    source = _Source(DOWN)
    assert await CloseReasonsService(source, copy).get() == R1
    assert source.calls == 1


async def test_nothing_at_all_means_no_list_and_never_an_error() -> None:
    assert await CloseReasonsService(_Source(DOWN), _Copy(None)).get() == []
    assert await CloseReasonsService(_Source(DOWN)).get() == []


async def test_connector_not_configured_falls_back_too() -> None:
    off = ConflictError("not configured", reason=Reason.ERP_NOT_CONFIGURED)
    assert await CloseReasonsService(_Source(off), _Copy(R2)).get() == R2


async def test_successful_answer_is_saved_as_the_copy() -> None:
    copy = _Copy()
    await CloseReasonsService(_Source(R1), copy).get()
    assert copy.stored == R1
    assert copy.saved == 1


async def test_failure_is_remembered_and_erp_is_not_asked_again_for_a_while() -> None:
    now = [0.0]
    source = _Source(DOWN, R1)
    service = CloseReasonsService(source, _Copy(R2), fail_memo_s=30, clock=lambda: now[0])
    assert await service.get() == R2
    now[0] = 29
    assert await service.get() == R2
    assert source.calls == 1
    now[0] = 31
    assert await service.get() == R1  # память сбоя истекла — ERP спрашивают снова
    assert source.calls == 2


async def test_five_concurrent_reads_with_erp_down_call_erp_once() -> None:
    source = _Source(DOWN, DOWN, DOWN, DOWN, DOWN)
    service = CloseReasonsService(source, _Copy(R2))
    results = await asyncio.gather(*(service.get() for _ in range(5)))
    assert results == [R2] * 5
    assert source.calls == 1


async def test_copy_write_failure_does_not_break_the_read() -> None:
    class Broken(_Copy):
        async def save(self, reasons: list[CloseReason]) -> None:
            raise RuntimeError("db down")

    assert await CloseReasonsService(_Source(R1), Broken()).get() == R1


async def test_unchanged_answer_is_not_written_again_on_every_ttl_cycle() -> None:
    now = [0.0]
    copy = _Copy()
    service = CloseReasonsService(_Source(R1, R1, R1, R1, R1), copy, ttl_s=60, clock=lambda: now[0])
    for minute in range(5):
        now[0] = minute * 61.0
        assert await service.get() == R1
    assert copy.saved == 1  # пять циклов TTL — одна запись


async def test_answer_equal_to_the_stored_copy_is_not_written_even_after_a_restart() -> None:
    copy = _Copy(R1)
    await CloseReasonsService(_Source(R1), copy).get()  # новый процесс: в памяти пусто
    assert copy.saved == 0


async def test_changed_answer_is_written_again() -> None:
    now = [0.0]
    copy = _Copy()
    service = CloseReasonsService(_Source(R1, R2), copy, ttl_s=60, clock=lambda: now[0])
    await service.get()
    now[0] = 61
    await service.get()
    assert (copy.stored, copy.saved) == (R2, 2)
