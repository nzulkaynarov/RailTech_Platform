"""WEB-LEAD-TG-BOT: a stale first-response deadline of a lead the bot already holds is cleared."""

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from app.config import Settings

pytestmark = pytest.mark.integration
REVISION = "9fe450958be7"


def _lead(conn: psycopg.Connection, owner_mode: str, assigned: bool) -> int:
    user_id = None
    if assigned:
        row = conn.execute(
            "INSERT INTO users (email, password_hash, full_name) "
            "VALUES ('mgr-deadline@example.com', 'x', 'M') RETURNING id"
        ).fetchone()
        assert row is not None
        user_id = int(row[0])
    row = conn.execute(
        "INSERT INTO leads (display_name, owner_mode, assigned_user_id, first_response_due_at) "
        "VALUES ('Лид', %s, %s, now() - interval '1 hour') RETURNING id",
        (owner_mode, user_id),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _due(conn: psycopg.Connection, lead_id: int) -> object:
    row = conn.execute(
        "SELECT first_response_due_at FROM leads WHERE id = %s", (lead_id,)
    ).fetchone()
    assert row is not None
    return row[0]


def test_only_unassigned_bot_leads_lose_the_deadline(
    alembic_config: Config, live_settings: Settings
) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        conn.execute("TRUNCATE leads RESTART IDENTITY CASCADE")
        conn.execute("DELETE FROM users WHERE email = 'mgr-deadline@example.com'")
        returned = _lead(conn, "bot", assigned=False)  # taken, then returned to the bot
        waiting = _lead(conn, "paused", assigned=False)  # web request nobody took
        taken = _lead(conn, "human", assigned=True)
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _due(conn, returned) is None
        assert _due(conn, waiting) is not None
        assert _due(conn, taken) is not None
    command.downgrade(alembic_config, f"{REVISION}-1")
    command.upgrade(alembic_config, "head")
