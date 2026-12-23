"""Нумерация реестра (runbook §2.1): форматы, год по Ташкенту, без пропусков и дублей при параллельных созданиях."""

import asyncio
import copy
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.clock import company_year
from app.container import Container
from app.services.numbering import NumberKind, allocate, check_template, format_number
from tests.domain import Person, deliver_erp
from tests.helpers import example

T0 = datetime(2026, 10, 26, 8, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("kind", "year", "value", "expected"),
    [
        (NumberKind.LETTER_IN, 2026, 104, "IN-104/26"),
        (NumberKind.LETTER_IN, 2026, 1, "IN-001/26"),
        (NumberKind.OUTGOING, 2026, 82, "OUT-082/26"),
        (NumberKind.MEMO, 2026, 31, "MEMO-2026/031"),
        (NumberKind.APPLICATION, 2027, 5, "APP-2027/005"),
        (NumberKind.REPORT, 2026, 1234, "REP-2026/1234"),
        (NumberKind.IMPORT, 2026, 12, "IMP-2026-0012"),
        (NumberKind.LETTER_IN, 2026, 1000, "IN-1000/26"),
    ],
)
def test_number_formats(kind: NumberKind, year: int, value: int, expected: str) -> None:
    assert format_number(kind, year, value) == expected


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{label}-{year}-{seq:4}", "SZ-2026-0012"),
        ("{label}/{yy}/{seq:6}", "SZ/26/000012"),
        ("{year}.{label}.{seq:1}", "2026.SZ.12"),
    ],
)
def test_template_renders_label_year_and_counter(template: str, expected: str) -> None:
    assert format_number(NumberKind.IMPORT, 2026, 12, "SZ", template) == expected


@pytest.mark.parametrize(
    ("template", "reason"),
    [
        ("{label}-{year}", "seq_required"),
        ("{label}-{seq:3}-{seq:3}", "seq_required"),
        ("{label}-{seq:4}", "year_required"),
        ("{label}-{label}-{label}-{label}-{year}-{seq:9}", "too_long"),
        ("{label}-{seq:0}", "seq_required"),
        ("{year}-{seq:3}", "label_required"),
        ("{label} {seq:3}", "invalid_template"),
        ("{label}-{seq:3}-{who}", "invalid_template"),
        ("ИМП-{label}-{seq:3}", "invalid_template"),
        ("{label}-{seq:3}" + "-" * 60, "too_long"),
        # счётчик растёт дальше {seq:1}: худший случай — 7 цифр, а не одна
        ("{label}{label}{label}{year}{seq:1}-----------", "too_long"),
    ],
)
def test_bad_template_is_refused(template: str, reason: str) -> None:
    assert check_template(template) == reason


def test_year_follows_company_timezone() -> None:
    # Ташкент = UTC+5: 31 декабря 19:00 UTC — уже 1 января по Ташкенту.
    assert company_year(datetime(2026, 12, 31, 18, 59, tzinfo=UTC)) == 2026
    assert company_year(datetime(2026, 12, 31, 19, 0, tzinfo=UTC)) == 2027


@pytest.mark.pg
async def test_numbers_are_sequential_and_independent_per_kind(container: Container) -> None:
    async with container.session_factory() as session, session.begin():
        assert [await allocate(session, NumberKind.LETTER_IN, T0) for _ in range(3)] == [
            "IN-001/26",
            "IN-002/26",
            "IN-003/26",
        ]
        assert await allocate(session, NumberKind.MEMO, T0) == "MEMO-2026/001"
        assert await allocate(session, NumberKind.OUTGOING, T0) == "OUT-001/26"
        assert await allocate(session, NumberKind.LETTER_IN, T0) == "IN-004/26"


@pytest.mark.pg
async def test_counter_restarts_on_new_year_by_tashkent_time(container: Container) -> None:
    last_2026 = datetime(2026, 12, 31, 18, 59, tzinfo=UTC)
    first_2027 = datetime(2026, 12, 31, 19, 0, tzinfo=UTC)
    async with container.session_factory() as session, session.begin():
        assert await allocate(session, NumberKind.LETTER_IN, last_2026) == "IN-001/26"
        assert await allocate(session, NumberKind.LETTER_IN, first_2027) == "IN-001/27"
        assert await allocate(session, NumberKind.MEMO, first_2027) == "MEMO-2027/001"
        assert await allocate(session, NumberKind.LETTER_IN, last_2026) == "IN-002/26"


@pytest.mark.pg
async def test_rolled_back_creation_does_not_burn_a_number(container: Container) -> None:
    """Откат транзакции создания возвращает счётчик: пропусков нет (отменённый номер не «сгорает» зря)."""
    async with container.session_factory() as session:
        await session.begin()
        assert await allocate(session, NumberKind.LETTER_IN, T0) == "IN-001/26"
        await session.rollback()
    async with container.session_factory() as session, session.begin():
        assert await allocate(session, NumberKind.LETTER_IN, T0) == "IN-001/26"


@pytest.mark.pg
async def test_fifty_parallel_allocations_have_no_gaps_or_duplicates(container: Container) -> None:
    """50 параллельных транзакций на отдельных соединениях, счётчик года ещё не создан: номера 1..50 ровно по разу."""

    async def one() -> str:
        async with container.session_factory() as session, session.begin():
            number = await allocate(session, NumberKind.LETTER_IN, T0)
            await asyncio.sleep(0)  # дать конкурентам войти в транзакцию, пока строка счётчика заблокирована
            return number

    numbers = await asyncio.gather(*(one() for _ in range(50)))
    assert sorted(numbers) == [f"IN-{n:03d}/26" for n in range(1, 51)]


# --- обозначения номеров (задача «Н», решение владельца 2026-11-13) -------------------------------------------------


def erp_numbering(registry: dict[str, Any]) -> dict[str, Any]:
    envelope = copy.deepcopy(example("erp/numbering.updated.v1"))
    envelope["data"] = {"registry": registry}
    envelope["time"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    return envelope


@pytest.mark.pg
async def test_labels_are_latin_by_default_and_follow_the_erp_event(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    url = "/api/v1/numbering-labels"
    got = (await client.get(url, headers=staff["registrar"].headers)).json()
    year = company_year(datetime.now(UTC)) % 100
    assert {i["kind"]: (i["label"], i["example"]) for i in got["items"]} == {
        "letter_in": ("IN", f"IN-001/{year:02d}"),
        "outgoing": ("OUT", f"OUT-001/{year:02d}"),
        "memo": ("MEMO", f"MEMO-{2000 + year}/001"),
        "application": ("APP", f"APP-{2000 + year}/001"),
        "report": ("REP", f"REP-{2000 + year}/001"),
        "import": ("IMP", f"IMP-{2000 + year}-0001"),
    }

    await deliver_erp(client, container, erp_numbering({"memo": {"label": "SZ"}}))

    after = (await client.get(url, headers=staff["registrar"].headers)).json()
    assert {i["kind"]: i["label"] for i in after["items"]}["memo"] == "SZ"
    async with container.session_factory() as session, session.begin():
        number = await allocate(session, NumberKind.MEMO, datetime.now(UTC))
    assert number.startswith("SZ-"), "новый номер — с новым обозначением, счётчик года продолжается"


@pytest.mark.pg
async def test_eds_has_no_way_to_write_the_setting(client: httpx.AsyncClient, staff: dict[str, Person]) -> None:
    """SET-01: настройку пишет только ERP — записи в EDS нет даже у администратора."""
    response = await client.put(
        "/api/v1/numbering-labels", json={"labels": {"memo": "SZ"}}, headers=staff["admin"].headers
    )
    assert response.status_code == 405


@pytest.mark.pg
async def test_import_template_from_erp_keeps_the_year_counter(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """ADR-0034 §2: шаблон номера импорта — настройка; счётчик года продолжается, другие виды прежние."""
    year = company_year(datetime.now(UTC))
    async with container.session_factory() as session, session.begin():
        assert await allocate(session, NumberKind.IMPORT, datetime.now(UTC)) == f"IMP-{year}-0001"

    await deliver_erp(client, container, erp_numbering({"import": {"label": "IM", "template": "{label}/{yy}/{seq:5}"}}))

    got = (await client.get("/api/v1/numbering-labels", headers=staff["registrar"].headers)).json()
    item = {i["kind"]: i for i in got["items"]}["import"]
    assert (item["label"], item["template"], item["example"]) == (
        "IM",
        "{label}/{yy}/{seq:5}",
        f"IM/{year % 100:02d}/00001",
    )
    async with container.session_factory() as session, session.begin():
        assert await allocate(session, NumberKind.IMPORT, datetime.now(UTC)) == f"IM/{year % 100:02d}/00002"
        assert await allocate(session, NumberKind.MEMO, datetime.now(UTC)) == f"MEMO-{year}/001"


@pytest.mark.parametrize(
    ("template", "reason"),
    [
        ("{label}-{year}", "seq_required"),
        ("IMP-{seq:4}", "label_required"),
        ("{label} {seq:4}", "invalid_template"),
        ("{label}-{seq:4}", "year_required"),
        ("{label}-{label}-{label}-{label}-{year}-{seq:9}", "too_long"),
        ("{label}{label}{label}{year}{seq:1}-----------", "too_long"),
    ],
)
def test_bad_template_is_named(template: str, reason: str) -> None:
    assert check_template(template) == reason
