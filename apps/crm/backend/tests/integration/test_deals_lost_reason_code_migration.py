"""DM-CLOSE-REASONS-1: `deals.lost_reason_code` — расширить и перенести (revision c2916dfdbdac)."""

import asyncio
from typing import Any

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from app import db
from app.config import Settings
from app.domain.close_reasons import CloseReason, lead_choices
from app.domain.errors import Reason, UpstreamUnavailableError
from app.services.close_reasons import CloseReasonsService, SqlCloseReasonCopyStore

pytestmark = pytest.mark.integration
REVISION = "c2916dfdbdac"

TEXTS = [
    ("Дорого", "PRICE"),
    ("  выбрали КОНКУРЕНТА ", "COMPETITOR"),
    ("Другое", "OTHER"),
    ("Клиент передумал", "CHANGED_MIND"),  # причина заявки ERP, пришедшая событием
    ("Qimmat", "PRICE"),  # подпись на другом языке
    ("Выбрал другого поставщика", None),  # не совпало: остаётся текстом
    ("Дорого, но не только", None),
]


def _deal(conn: psycopg.Connection, stage: str, reason: str | None) -> int:
    row = conn.execute(
        "INSERT INTO deals (title, stage, lost_reason) VALUES ('Сделка', %s, %s) RETURNING id",
        (stage, reason),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _codes(conn: psycopg.Connection) -> dict[int, tuple[str | None, str | None]]:
    rows = conn.execute("SELECT id, lost_reason, lost_reason_code FROM deals").fetchall()
    return {int(r[0]): (r[1], r[2]) for r in rows}


def test_texts_that_equal_a_label_get_a_code_and_nothing_is_lost(
    alembic_config: Config, live_settings: Settings
) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        conn.execute("TRUNCATE deals RESTART IDENTITY CASCADE")
        ids = [_deal(conn, "lost", text) for text, _ in TEXTS]
        won = _deal(conn, "won", None)
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        after = _codes(conn)
        for deal_id, (text, code) in zip(ids, TEXTS, strict=True):
            assert after[deal_id] == (text, code), text  # старая колонка не менялась
        assert after[won] == (None, None)
    command.downgrade(alembic_config, f"{REVISION}-1")
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        again = _codes(conn)
        assert again[ids[0]] == (
            "Дорого",
            "PRICE",
        )  # откат и повтор: колонка создана заново, перенос тот же
        assert [again[i][0] for i in ids] == [text for text, _ in TEXTS]
    command.upgrade(alembic_config, "head")


def _copy_row(conn: psycopg.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT value FROM settings WHERE key = 'close_reasons_copy'").fetchone()
    return row[0] if row else None


def test_migration_puts_the_initial_copy_only_if_absent_and_downgrade_removes_it(
    alembic_config: Config, live_settings: Settings
) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _copy_row(conn) is None  # откат убрал начальную копию
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        copy = _copy_row(conn)
        assert copy is not None
        assert [i["code"] for i in copy["items"]] == [
            "PRICE",
            "COMPETITOR",
            "NO_BUDGET",
            "NOT_RELEVANT",
            "NO_CONTACT",
            "OTHER",
        ]
    # уже записанная сервисом копия не затирается
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('close_reasons_copy', '{\"items\": []}')"
        )
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _copy_row(conn) == {"items": []}
    command.downgrade(alembic_config, f"{REVISION}-1")
    command.upgrade(alembic_config, "head")


def test_clean_database_with_erp_down_still_offers_six_lead_reasons(
    alembic_config: Config, live_settings: Settings
) -> None:
    """После миграции на чистой базе и при лежащем ERP окно «Отказ» показывает шесть причин."""
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    command.upgrade(alembic_config, "head")

    class ErpDown:
        async def close_reasons(self) -> list[CloseReason]:
            raise UpstreamUnavailableError("down", reason=Reason.ERP_UNAVAILABLE)

    async def window() -> list[str]:
        engine = db.create_engine(live_settings)
        try:
            store = SqlCloseReasonCopyStore(db.create_session_factory(engine))
            reasons = await CloseReasonsService(ErpDown(), store).get()
        finally:
            await engine.dispose()
        return [r.code for r in lead_choices(reasons)]

    assert asyncio.run(window()) == [
        "PRICE",
        "COMPETITOR",
        "NO_BUDGET",
        "NOT_RELEVANT",
        "NO_CONTACT",
        "OTHER",
    ]
