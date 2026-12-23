"""SET-01 (DM-NUMBERING-1, «расширить»): источник настройки нумерации — ERP, `number_labels` — копия для выдачи номера.

Событие `erp.numbering.updated` пишет присланные виды и не трогает остальные; выдача номера читает свою копию и работает
при недоступной ERP. Записи настройки в EDS нет; настроенное здесь раньше уходит в ERP снимком `eds.numbering.snapshot`.
"""

import asyncio
import copy
import json
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from alembic import command
from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import create_engine, text
from sqlalchemy.dialects.postgresql import Insert

from app.config import Settings
from app.container import Container
from app.models import NumberLabel
from app.services import numbering
from app.services.numbering import NumberKind, allocate
from app.services.numbering_transfer import publish_snapshot
from tests.conftest import alembic_config
from tests.domain import deliver_erp, outbox
from tests.helpers import EVENTS, example

pytestmark = pytest.mark.pg
T = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)


def erp_event(registry: dict[str, Any], at: datetime = T, written_at: datetime | None = None) -> dict[str, Any]:
    envelope = copy.deepcopy(example("erp/numbering.updated.v1"))
    envelope["data"] = {"registry": registry}
    if written_at is not None:
        envelope["data"]["written_at"] = written_at.isoformat().replace("+00:00", "Z")
    envelope["time"] = at.isoformat().replace("+00:00", "Z")
    return envelope


async def number(container: Container, kind: NumberKind) -> str:
    async with container.session_factory() as session, session.begin():
        return await allocate(session, kind, T)


async def written_here(container: Container, at: datetime | None, **rows: str) -> None:
    """Строка копии, записанная до переезда записи в ERP (`at` — время записи здесь, `None` — старше этого учёта)."""
    async with container.session_factory() as session, session.begin():
        for kind, label in rows.items():
            session.add(NumberLabel(kind=kind, label=label, source_at=at))


async def snapshots(container: Container) -> dict[str, dict[str, Any]]:
    return {e["data"]["mode"]: e["data"] for e in await outbox(container, "numbering.snapshot")}


async def test_erp_event_sets_label_and_template_and_new_numbers_follow_it(
    client: httpx.AsyncClient, container: Container
) -> None:
    first = await number(container, NumberKind.IMPORT)

    status = await deliver_erp(
        client,
        container,
        erp_event({"import": {"label": "SZ", "template": "{label}/{yy}-{seq:3}"}, "outgoing": {"label": "ISX"}}),
    )

    assert status == "processed"
    assert first == "IMP-2026-0001", "выданный номер остался прежним"
    assert await number(container, NumberKind.IMPORT) == "SZ/26-002", "счётчик продолжается, обозначение и шаблон новые"
    assert (await number(container, NumberKind.OUTGOING)).startswith("ISX-")


async def test_empty_or_partial_erp_snapshot_does_not_wipe_what_was_configured_here(
    client: httpx.AsyncClient, container: Container
) -> None:
    """Первая публикация ERP до переноса несёт не всё: настроенное в EDS остаётся."""
    await written_here(container, None, memo="SZ", outgoing="ISX")

    await deliver_erp(client, container, erp_event({}))
    await deliver_erp(client, container, erp_event({"report": {"label": "RPT"}}))

    async with container.session_factory() as session:
        got = await numbering.labels(session)
    assert (got[NumberKind.MEMO], got[NumberKind.OUTGOING], got[NumberKind.REPORT]) == ("SZ", "ISX", "RPT")


async def apply_at_once(
    container: Container,
    first: tuple[dict[str, Any], datetime],
    second: tuple[dict[str, Any], datetime],
) -> None:
    """Два события в параллельных транзакциях: первое прочитало копию и задержано перед записью, пока второе не
    закончит (или секунду — когда второе ждёт блокировку первого)."""
    read, done = asyncio.Event(), asyncio.Event()

    async def apply(event: tuple[dict[str, Any], datetime], hold: bool) -> None:
        async with container.session_factory() as session, session.begin():
            execute = session.execute

            async def held(statement: Any, *args: Any, **kwargs: Any) -> Any:
                if isinstance(statement, Insert) and not read.is_set():
                    read.set()
                    with suppress(TimeoutError):
                        await asyncio.wait_for(done.wait(), 1.0)
                return await execute(statement, *args, **kwargs)

            if hold:
                session.execute = held  # type: ignore[method-assign]
            await numbering.apply_erp_registry(session, *event)

    one = asyncio.create_task(apply(first, hold=True))
    await read.wait()
    two = asyncio.create_task(apply(second, hold=False))
    two.add_done_callback(lambda _: done.set())
    await asyncio.gather(one, two)


async def test_older_event_applied_at_the_same_time_does_not_win(container: Container) -> None:
    await written_here(container, T - timedelta(minutes=1), memo="MEM")

    await apply_at_once(
        container, ({"memo": {"label": "OLD"}}, T), ({"memo": {"label": "NEW"}}, T + timedelta(seconds=1))
    )

    async with container.session_factory() as session:
        assert (await numbering.labels(session))[NumberKind.MEMO] == "NEW"


async def test_two_events_applied_at_the_same_time_cannot_give_two_kinds_one_label(container: Container) -> None:
    await apply_at_once(
        container, ({"memo": {"label": "AAA"}}, T), ({"report": {"label": "AAA"}}, T + timedelta(seconds=1))
    )

    async with container.session_factory() as session:
        got = await numbering.labels(session)
    assert len({label.casefold() for label in got.values()}) == len(got)


async def test_older_event_does_not_overwrite_a_newer_one(client: httpx.AsyncClient, container: Container) -> None:
    await deliver_erp(client, container, erp_event({"memo": {"label": "NEW"}}, T + timedelta(minutes=5)))
    await deliver_erp(client, container, erp_event({"memo": {"label": "OLD"}}, T))  # доставлено позже, создано раньше

    async with container.session_factory() as session:
        assert (await numbering.labels(session))[NumberKind.MEMO] == "NEW"


async def test_a_repeated_event_changes_nothing(client: httpx.AsyncClient, container: Container) -> None:
    envelope = erp_event({"memo": {"label": "SZ"}})
    await deliver_erp(client, container, envelope)
    assert (await number(container, NumberKind.MEMO)) == "SZ-2026/001"

    await deliver_erp(client, container, envelope)

    assert (await number(container, NumberKind.MEMO)) == "SZ-2026/002"


async def test_two_kinds_may_swap_labels_in_one_save(client: httpx.AsyncClient, container: Container) -> None:
    await deliver_erp(client, container, erp_event({"memo": {"label": "AA"}, "outgoing": {"label": "BB"}}))

    swapped = {"memo": {"label": "BB"}, "outgoing": {"label": "AA"}}
    await deliver_erp(client, container, erp_event(swapped, T + timedelta(minutes=1)))

    async with container.session_factory() as session:
        got = await numbering.labels(session)
    assert (got[NumberKind.MEMO], got[NumberKind.OUTGOING]) == ("BB", "AA")


async def test_bad_values_from_the_event_are_skipped_and_do_not_block_the_rest(
    client: httpx.AsyncClient, container: Container
) -> None:
    envelope = erp_event({"memo": {"label": "SZ"}, "report": {"label": "OUT"}})
    envelope["data"]["registry"]["import"] = {"template": "{label}-{seq:4}"}  # без года: счётчик повторится

    assert await deliver_erp(client, container, envelope) == "processed"
    async with container.session_factory() as session:
        got = await numbering.labels(session)
        shapes = await numbering.templates(session)
    assert got[NumberKind.MEMO] == "SZ"
    assert got[NumberKind.REPORT] == "REP", "обозначение занято видом «исходящие»"
    assert shapes[NumberKind.IMPORT] == "{label}-{year}-{seq:4}"


async def test_numbers_are_issued_while_erp_is_unreachable(
    client: httpx.AsyncClient, container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    await deliver_erp(client, container, erp_event({"memo": {"label": "SZ"}}))

    async def down(*_: Any, **__: Any) -> None:
        raise httpx.ConnectError("erp is down")

    monkeypatch.setattr(httpx.AsyncClient, "send", down)  # любой исходящий HTTP-вызов из EDS падает
    assert (await number(container, NumberKind.MEMO)) == "SZ-2026/001"
    assert (await number(container, NumberKind.MEMO)) == "SZ-2026/002"


async def test_snapshot_carries_only_what_a_person_set_and_matches_the_contract(
    container: Container,
) -> None:
    assert await publish_snapshot(container.bus, container.session_factory) is False, "умолчания — переносить нечего"
    assert await outbox(container, "numbering.snapshot") == []

    await written_here(container, None, memo="SZ", outgoing="OUT")  # OUT — как умолчание: переносить нечего

    assert await publish_snapshot(container.bus, container.session_factory) is True
    assert await snapshots(container) == {"if_absent": {"registry": {"memo": {"label": "SZ"}}, "mode": "if_absent"}}


async def test_saves_made_here_before_the_move_are_resent_with_their_last_write_time(
    container: Container,
) -> None:
    """Сохранение в EDS, не дошедшее до ERP, не теряется при выкладке: снимок `apply` несёт все строки со временем
    записи (и возврат к умолчанию) и самое позднее из этих времён — по нему ERP решает, новее ли копия."""
    await written_here(container, T, memo="MEMO")
    await written_here(container, T + timedelta(hours=1), outgoing="ISX")
    await written_here(container, None, report="RPT")

    await publish_snapshot(container.bus, container.session_factory)

    data = (await snapshots(container))["apply"]
    assert data == {
        "registry": {"memo": {"label": "MEMO"}, "outgoing": {"label": "ISX"}},
        "mode": "apply",
        "written_at": (T + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
    }
    schema = json.loads((EVENTS / "eds" / "numbering.snapshot.v1.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(data)


async def test_after_the_move_the_resent_copy_carries_the_erp_write_time(
    client: httpx.AsyncClient, container: Container
) -> None:
    """Копию пишут события ERP: её время — время ERP, поэтому снимок при старте не новее известного ERP."""
    await deliver_erp(client, container, erp_event({"memo": {"label": "SZ"}}, written_at=T))

    await publish_snapshot(container.bus, container.session_factory)

    assert (await snapshots(container))["apply"]["written_at"] == T.isoformat().replace("+00:00", "Z")


async def test_snapshot_rolled_back_with_its_transaction_leaves_no_event(container: Container) -> None:
    from app.services import events

    data = {"registry": {"memo": {"label": "SZ"}}}
    async with container.session_factory() as session:
        await session.begin()
        await events.publish(container.bus, session, "numbering.snapshot", data, subject="numbering")
        await session.rollback()
    assert await outbox(container, "numbering.snapshot") == []


async def test_event_then_transfer_roundtrip_keeps_the_values(client: httpx.AsyncClient, container: Container) -> None:
    """Настроено здесь → снимок → ERP подтверждает теми же значениями → копия прежняя."""
    await written_here(container, None, memo="SZ")
    await publish_snapshot(container.bus, container.session_factory)
    sent = (await snapshots(container))["if_absent"]["registry"]

    await deliver_erp(client, container, erp_event(sent))  # что ERP вернёт после приёма

    async with container.session_factory() as session:
        assert (await numbering.labels(session))[NumberKind.MEMO] == "SZ"


def test_migration_keeps_values_both_ways(database: str, settings: Settings) -> None:
    cfg = alembic_config()
    engine = create_engine(settings.sqlalchemy_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO number_labels (kind, label, template, source_at) "
                    "VALUES ('import', 'SZ', '{label}-{year}-{seq:4}', now())"
                )
            )
        command.downgrade(cfg, "afc1f1d7ad1f")
        with engine.connect() as conn:
            row = conn.execute(text("SELECT label, template FROM number_labels WHERE kind='import'")).one()
            assert tuple(row) == ("SZ", "{label}-{year}-{seq:4}")
            columns = {
                c[0]
                for c in conn.execute(
                    text("SELECT column_name FROM information_schema.columns WHERE table_name='number_labels'")
                )
            }
            assert "source_at" not in columns
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT label FROM number_labels WHERE kind='import'")).scalar() == "SZ"
    finally:
        command.upgrade(cfg, "head")
        engine.dispose()
