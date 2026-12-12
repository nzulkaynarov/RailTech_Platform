"""DM-CLOSE-REASONS-1: `deals.lost_reason_code` — расширить и перенести (revision c2916dfdbdac)."""

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from app.config import Settings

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
