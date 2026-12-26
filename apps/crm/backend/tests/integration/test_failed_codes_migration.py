"""The column that counts wrong codes comes and goes with its revision (SEC-CRM-3)."""

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from app.config import Settings

pytestmark = pytest.mark.integration

REVISION = "761a4810e220"

COLUMN_SQL = """
SELECT is_nullable, column_default FROM information_schema.columns
WHERE table_name = 'users' AND column_name = 'failed_codes'
"""

INSERT_SQL = """
INSERT INTO users (email, password_hash, full_name, failed_logins)
VALUES ('codes-migration@railtech.uz', 'x', 'Migration Row', 4)
"""


def test_up_down_up_on_filled_data(alembic_config: Config, live_settings: Settings) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert conn.execute(COLUMN_SQL).fetchone() is None
        conn.execute("DELETE FROM users WHERE email = 'codes-migration@railtech.uz'")
        conn.execute(INSERT_SQL)

    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn) as conn:
        assert conn.execute(COLUMN_SQL).fetchone() == ("NO", "0")
        row = conn.execute(
            "SELECT failed_codes, failed_logins FROM users "
            "WHERE email = 'codes-migration@railtech.uz'"
        ).fetchone()
    assert row == (0, 4)

    command.downgrade(alembic_config, f"{REVISION}-1")
    command.upgrade(alembic_config, "head")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        conn.execute("DELETE FROM users WHERE email = 'codes-migration@railtech.uz'")
