"""CONTRACT-ROLE: template "Manager" gets `eds.projects: full`; manual admin changes survive."""

from typing import cast

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg.types.json import Jsonb

from app.config import Settings
from app.domain.platform_roles import default_roles

pytestmark = pytest.mark.integration
REVISION = "c4e8a1d72f05"


def _put(conn: psycopg.Connection, code: str, access: dict[str, str]) -> None:
    conn.execute("DELETE FROM user_platform_roles")
    conn.execute("DELETE FROM platform_roles WHERE code = %s", (code,))
    conn.execute(
        "INSERT INTO platform_roles (code, name, is_system, access, restricted_fields) "
        "VALUES (%s, %s, false, %s, %s)",
        (code, code, Jsonb(access), Jsonb([])),
    )


def _level(conn: psycopg.Connection, code: str) -> str | None:
    row = conn.execute(
        "SELECT access->>'eds.projects' FROM platform_roles WHERE code = %s", (code,)
    ).fetchone()
    assert row is not None
    level: str | None = row[0]
    return level


def test_default_manager_template_works_on_projects() -> None:
    roles = {str(r["code"]): cast(dict[str, str], r["access"]) for r in default_roles()}
    assert roles["tpl:MANAGER"]["eds.projects"] == "full"
    assert roles["tpl:LAWYER"]["eds.projects"] == "read"  # owner has not decided yet


def test_only_the_old_default_is_upgraded_and_downgrade_is_symmetric(
    alembic_config: Config, live_settings: Settings
) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        _put(conn, "tpl:MANAGER", {"crm.leads": "full", "eds.projects": "read"})
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _level(conn, "tpl:MANAGER") == "full"
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _level(conn, "tpl:MANAGER") == "read"
        # an administrator removed the section: the migration must not bring it back
        _put(conn, "tpl:MANAGER", {"crm.leads": "full"})
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _level(conn, "tpl:MANAGER") is None
    command.downgrade(alembic_config, f"{REVISION}-1")
    command.upgrade(alembic_config, "head")
