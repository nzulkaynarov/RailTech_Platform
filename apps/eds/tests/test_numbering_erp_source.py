"""SET-01 (DM-NUMBERING-1, «расширить»): источник настройки нумерации — ERP, `number_labels` — копия для выдачи номера.

Событие `erp.numbering.updated` пишет присланные виды и не трогает остальные; выдача номера читает свою копию и работает
при недоступной ERP; перенос текущих значений в ERP — `eds.numbering.snapshot` при старте воркера.
"""

import copy
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from alembic import command
from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import create_engine, text

from app.config import Settings
from app.container import Container
from app.services import numbering
from app.services.numbering import NumberKind, allocate
from app.services.numbering_transfer import publish_snapshot
from tests.conftest import alembic_config
from tests.domain import Person, deliver_erp, outbox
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


async def put_labels(client: httpx.AsyncClient, staff: dict[str, Person], **labels: str) -> None:
    response = await client.put("/api/v1/numbering-labels", json={"labels": labels}, headers=staff["admin"].headers)
    assert response.status_code == 200, response.text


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
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Первая публикация ERP до переноса несёт не всё: настроенное в EDS остаётся."""
    await put_labels(client, staff, memo="SZ", outgoing="ISX")

    await deliver_erp(client, container, erp_event({}))
    await deliver_erp(client, container, erp_event({"report": {"label": "RPT"}}))

    async with container.session_factory() as session:
        got = await numbering.labels(session)
    assert (got[NumberKind.MEMO], got[NumberKind.OUTGOING], got[NumberKind.REPORT]) == ("SZ", "ISX", "RPT")


async def test_older_event_does_not_overwrite_a_newer_one(client: httpx.AsyncClient, container: Container) -> None:
    await deliver_erp(client, container, erp_event({"memo": {"label": "NEW"}}, T + timedelta(minutes=5)))
    await deliver_erp(client, container, erp_event({"memo": {"label": "OLD"}}, T))  # доставлено позже, создано раньше

    async with container.session_factory() as session:
        assert (await numbering.labels(session))[NumberKind.MEMO] == "NEW"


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
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    assert await publish_snapshot(container.bus, container.session_factory) is False, "умолчания — переносить нечего"
    assert await outbox(container, "numbering.snapshot") == []

    await put_labels(client, staff, memo="SZ", outgoing="OUT")  # OUT — как умолчание: переносить нечего
    async with container.session_factory() as session, session.begin():
        await numbering.set_templates(session, {"import": "{label}-{year}-{seq:5}"})

    assert await publish_snapshot(container.bus, container.session_factory) is True
    events = await outbox(container, "numbering.snapshot")
    transfer = [e["data"] for e in events if e["data"]["mode"] == "if_absent"]
    assert transfer == [
        {
            "registry": {"import": {"template": "{label}-{year}-{seq:5}"}, "memo": {"label": "SZ"}},
            "mode": "if_absent",
        }
    ]


async def test_snapshot_rolled_back_with_its_transaction_leaves_no_event(container: Container) -> None:
    from app.services import events

    data = {"registry": {"memo": {"label": "SZ"}}}
    async with container.session_factory() as session:
        await session.begin()
        await events.publish(container.bus, session, "numbering.snapshot", data, subject="numbering")
        await session.rollback()
    assert await outbox(container, "numbering.snapshot") == []


async def test_event_then_transfer_roundtrip_keeps_the_values(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Настроено здесь → снимок → ERP подтверждает теми же значениями → копия прежняя."""
    await put_labels(client, staff, memo="SZ")
    await publish_snapshot(container.bus, container.session_factory)
    sent = next(e for e in await outbox(container, "numbering.snapshot") if e["data"]["mode"] == "if_absent")["data"][
        "registry"
    ]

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


# ── запись здесь: снимок «принять как есть» (срез 1: пишущая сторона фактически EDS) ───────────────────────────────


async def put_body(client: httpx.AsyncClient, staff: dict[str, Person], body: dict[str, Any]) -> None:
    response = await client.put("/api/v1/numbering-labels", json=body, headers=staff["admin"].headers)
    assert response.status_code == 200, response.text


async def test_every_save_publishes_the_whole_state_as_an_apply_snapshot(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    before = datetime.now(UTC)
    await put_body(client, staff, {"labels": {"outgoing": "ISX"}})

    (event,) = await outbox(container, "numbering.snapshot")
    data = event["data"]
    assert data["mode"] == "apply"
    assert before - timedelta(seconds=1) <= datetime.fromisoformat(data["written_at"]) <= datetime.now(UTC)
    assert data["registry"]["outgoing"] == {"label": "ISX"}
    assert data["registry"]["memo"] == {"label": "MEMO"}, "состояние целиком, в том числе умолчания"
    assert data["registry"]["import"] == {"label": "IMP", "template": "{label}-{year}-{seq:4}"}
    schema = json.loads((EVENTS / "eds" / "numbering.snapshot.v1.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(data)


async def test_bus_was_down_then_a_template_only_save_still_brings_erp_to_the_same_label(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Первое сохранение (outgoing=ISX) до ERP не дошло; второе меняет только шаблон `import` — и всё равно несёт ISX,
    а не только шаблон: ERP не опубликует старое обозначение поверх."""
    await put_body(client, staff, {"labels": {"outgoing": "ISX"}})
    async with container.session_factory() as session, session.begin():
        await session.execute(text("DELETE FROM rt_bus_outbox"))  # событие потеряно
    await put_body(client, staff, {"labels": {}, "templates": {"import": "{label}/{yy}/{seq:5}"}})

    (event,) = await outbox(container, "numbering.snapshot")
    assert event["data"]["registry"]["outgoing"] == {"label": "ISX"}
    assert event["data"]["registry"]["import"]["template"] == "{label}/{yy}/{seq:5}"


async def test_erp_event_older_than_a_save_here_does_not_roll_the_save_back(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    now = datetime.now(UTC)
    await deliver_erp(client, container, erp_event({"outgoing": {"label": "FIRST"}}, now - timedelta(hours=2)))
    await put_body(client, staff, {"labels": {"outgoing": "ISX"}})  # строка уже есть: запись обновляет её
    await deliver_erp(client, container, erp_event({"outgoing": {"label": "OLD"}}, now - timedelta(hours=1)))
    async with container.session_factory() as session:
        assert (await numbering.labels(session))[NumberKind.OUTGOING] == "ISX"

    await deliver_erp(
        client, container, erp_event({"outgoing": {"label": "ISX2"}}, datetime.now(UTC) + timedelta(minutes=1))
    )
    async with container.session_factory() as session:
        assert (await numbering.labels(session))[NumberKind.OUTGOING] == "ISX2", "более новое от ERP применяется"


async def test_late_erp_confirmation_of_save_a_does_not_roll_back_save_b(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    """Сохранение A (ISA), через секунды B (ISB); ERP обработала снимок A и подтверждает его позже B: время публикации
    подтверждения новее, но время записи — A, поэтому EDS остаётся на ISB и номер выходит с ISB."""
    await put_body(client, staff, {"labels": {"outgoing": "ISA"}})
    first = datetime.now(UTC)
    await put_body(client, staff, {"labels": {"outgoing": "ISB"}})

    status = await deliver_erp(
        client,
        container,
        erp_event({"outgoing": {"label": "ISA"}}, at=datetime.now(UTC) + timedelta(minutes=1), written_at=first),
    )

    assert status == "processed"
    assert (await number(container, NumberKind.OUTGOING)).startswith("ISB-")
    # Следующее сохранение (только шаблон) несёт ISB, а не ISA: ERP получит верное и подтвердит верным.
    await put_body(client, staff, {"labels": {}, "templates": {"import": "{label}/{yy}/{seq:5}"}})
    last = (await outbox(container, "numbering.snapshot"))[-1]["data"]
    assert last["registry"]["outgoing"] == {"label": "ISB"}


async def test_erp_confirmation_of_the_latest_save_is_applied(
    client: httpx.AsyncClient, container: Container, staff: dict[str, Person]
) -> None:
    await put_body(client, staff, {"labels": {"outgoing": "ISA"}})
    saved = datetime.now(UTC)
    await put_body(client, staff, {"labels": {"outgoing": "ISB"}})
    await deliver_erp(
        client,
        container,
        erp_event({"outgoing": {"label": "ISB"}}, at=datetime.now(UTC), written_at=saved + timedelta(seconds=5)),
    )
    async with container.session_factory() as session:
        assert (await numbering.labels(session))[NumberKind.OUTGOING] == "ISB"
