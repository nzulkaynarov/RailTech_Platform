"""Справочник должностей из ERP и копия в CRM (DM-POSITIONS-1)."""

import respx

from app.config import Settings
from app.domain.errors import Reason, UpstreamUnavailableError
from app.domain.staff_positions import StaffPosition, parse_staff_position
from app.integrations.erp_dictionaries import HttpxErpDictionaryClient
from app.security.secrets_store import SecretsStore
from app.services.staff_positions import StaffPositionsService, parse_copy

BASE = "https://erp.internal"
URL = f"{BASE}/api/integration/v1/dictionaries/staff-positions"


class _Store(SecretsStore):
    def __init__(self) -> None:
        super().__init__(None, None)  # type: ignore[arg-type]

    @property
    def enabled(self) -> bool:
        return False


async def test_reads_the_dictionary_and_skips_bad_rows() -> None:
    row = {
        "code": "engineer",
        "name": {"ru": "Инженер", "uz": "Muhandis", "en": "Engineer"},
        "sort_order": 10,
        "is_active": True,
    }
    client = HttpxErpDictionaryClient(_Store(), Settings(erp_base_url=BASE, erp_service_token="t"))
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(URL).respond(
            200, json=[row, {"code": ""}, "junk", {**row, "code": "x", "name": {"ru": ""}}]
        )
        positions = await client.staff_positions()
    assert route.calls.last.request.headers["Authorization"] == "Bearer t"
    assert positions == [StaffPosition("engineer", "Инженер", "Muhandis", "Engineer", True, 10)]


def test_tolerant_reader_defaults() -> None:
    position = parse_staff_position({"code": " chief ", "name": {"ru": "Главный"}})
    assert position == StaffPosition("chief", "Главный", "", "", True, 0)
    assert parse_staff_position({"code": "x"}) is None


P1 = [StaffPosition("engineer", "Инженер", "Muhandis", "Engineer", True, 10)]
P2 = [*P1, StaffPosition("driver", "Водитель", "", "", False, 20)]
DOWN = UpstreamUnavailableError("down", reason=Reason.ERP_UNAVAILABLE)


class _Source:
    def __init__(self, *answers: list[StaffPosition] | Exception) -> None:
        self.answers, self.calls = list(answers), 0

    async def staff_positions(self) -> list[StaffPosition]:
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class _Copy:
    def __init__(self, stored: list[StaffPosition] | None = None) -> None:
        self.stored, self.saved = stored, 0

    async def load(self) -> list[StaffPosition] | None:
        return self.stored

    async def save(self, positions: list[StaffPosition]) -> None:
        self.stored, self.saved = positions, self.saved + 1


async def test_erp_down_uses_the_saved_copy_and_never_raises() -> None:
    service = StaffPositionsService(_Source(DOWN), _Copy(P2))
    assert await service.get() == P2


async def test_erp_down_and_no_copy_means_empty_list_not_an_error() -> None:
    assert await StaffPositionsService(_Source(DOWN), _Copy(None)).get() == []
    assert await StaffPositionsService(_Source(DOWN)).get() == []


async def test_copy_is_written_only_when_the_list_changed() -> None:
    now = [0.0]
    copy = _Copy()
    service = StaffPositionsService(_Source(P1, P1, P1, P2), copy, ttl_s=60, clock=lambda: now[0])
    for minute in range(3):
        now[0] = minute * 61.0
        assert await service.get() == P1
    assert copy.saved == 1  # три чтения ERP, одна запись
    now[0] = 3 * 61.0
    assert await service.get() == P2
    assert copy.saved == 2


async def test_copy_matching_the_stored_one_is_not_rewritten_after_restart() -> None:
    copy = _Copy(P1)
    await StaffPositionsService(_Source(P1), copy).get()
    assert copy.saved == 0


async def test_empty_answer_never_overwrites_a_good_copy() -> None:
    copy = _Copy(P1)
    await StaffPositionsService(_Source([]), copy).get()
    assert copy.stored == P1
    assert copy.saved == 0


def test_foreign_copy_format_is_no_list() -> None:
    assert parse_copy(None) is None
    assert parse_copy({"items": "x"}) is None
    assert parse_copy({"items": []}) is None
