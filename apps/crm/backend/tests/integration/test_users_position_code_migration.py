"""DM-POSITIONS-1: `users.position_code` — расширить (revision 8456f548bd5d)."""

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from app.config import Settings

pytestmark = pytest.mark.integration
REVISION = "8456f548bd5d"


def _columns(conn: psycopg.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'"
    ).fetchall()
    return {r[0] for r in rows}


def test_up_down_up_on_filled_data_keeps_the_text_and_adds_an_empty_code(
    alembic_config: Config, live_settings: Settings
) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert "position_code" not in _columns(conn)
        conn.execute("TRUNCATE users RESTART IDENTITY CASCADE")
        for i, position in enumerate(["Инженер", None, "  Главный инженер "]):
            conn.execute(
                "INSERT INTO users (email, password_hash, full_name, position) "
                "VALUES (%s, 'x', 'Имя', %s)",
                (f"person{i}@railtech.uz", position),
            )
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        rows = conn.execute("SELECT position, position_code FROM users ORDER BY id").fetchall()
        assert rows == [("Инженер", None), (None, None), ("  Главный инженер ", None)]
        conn.execute("UPDATE users SET position_code = 'engineer' WHERE position = 'Инженер'")
    # откат на непустых данных: колонка уходит, текст остаётся; повтор безопасен
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert "position_code" not in _columns(conn)
        assert conn.execute("SELECT count(*) FROM users WHERE position IS NOT NULL").fetchone() == (
            2,
        )
    command.upgrade(alembic_config, REVISION)
    command.upgrade(alembic_config, "head")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert "position_code" in _columns(conn)
