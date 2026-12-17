"""RESP-1: the system role DIRECTOR gets `crm.leads.override`; personal rows of holders follow."""

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg.types.json import Jsonb

from app.config import Settings

pytestmark = pytest.mark.integration
REVISION = "5b1d8e3a7c92"
KEY = "crm.leads.override"


def _role_level(conn: psycopg.Connection) -> str | None:
    row = conn.execute(
        "SELECT access->>'crm.leads.override' FROM platform_roles WHERE code = 'DIRECTOR'"
    ).fetchone()
    assert row is not None
    level: str | None = row[0]
    return level


def _personal_level(conn: psycopg.Connection, user_id: int) -> str | None:
    row = conn.execute(
        "SELECT access->>'crm.leads.override' FROM platform_roles "
        "WHERE kind = 'personal' AND owner_user_id = %s",
        (user_id,),
    ).fetchone()
    assert row is not None
    level: str | None = row[0]
    return level


def _holder(conn: psycopg.Connection, director_id: int) -> int:
    row = conn.execute(
        "INSERT INTO users (email, password_hash, full_name) VALUES ('d@dov.test', 'x', 'D') "
        "RETURNING id"
    ).fetchone()
    assert row is not None
    user_id = int(row[0])
    conn.execute(
        "INSERT INTO user_platform_roles_reserve (user_id, role_id) VALUES (%s, %s)",
        (user_id, director_id),
    )
    conn.execute(
        "INSERT INTO platform_roles (code, name, is_system, kind, owner_user_id, access, "
        "restricted_fields) VALUES (NULL, %s, false, 'personal', %s, %s, %s)",
        (f"personal:{user_id}", user_id, Jsonb({"crm.leads": "read"}), Jsonb([])),
    )
    return user_id


def test_director_and_its_holders_get_the_capability_and_downgrade_is_symmetric(
    alembic_config: Config, live_settings: Settings
) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        conn.execute("DELETE FROM users WHERE email = 'd@dov.test'")
        director = conn.execute("SELECT id FROM platform_roles WHERE code = 'DIRECTOR'").fetchone()
        assert director is not None
        conn.execute(
            "UPDATE platform_roles SET access = access - %s WHERE code = 'DIRECTOR'", (KEY,)
        )
        holder = _holder(conn, int(director[0]))
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _role_level(conn) == "full"
        assert _personal_level(conn, holder) == "full"
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _role_level(conn) is None
        assert _personal_level(conn, holder) is None
        conn.execute(
            "DELETE FROM platform_roles WHERE kind = 'personal' AND owner_user_id = %s", (holder,)
        )
        conn.execute("DELETE FROM users WHERE id = %s", (holder,))
    command.upgrade(alembic_config, "head")
