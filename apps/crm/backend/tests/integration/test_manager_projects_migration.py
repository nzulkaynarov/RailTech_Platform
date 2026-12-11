"""CONTRACT-ROLE: template "Manager" gets `eds.projects: full`; manual admin changes survive."""

import asyncio
from typing import cast

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg.types.json import Jsonb

from app import db
from app.cli.verify_personal_rows import verify
from app.config import Settings
from app.domain.platform_roles import crm_policies, default_roles, role_subject

pytestmark = pytest.mark.integration
REVISION = "c4e8a1d72f05"


def _put(conn: psycopg.Connection, code: str, access: dict[str, str]) -> None:
    conn.execute("DELETE FROM user_platform_roles")
    conn.execute("DELETE FROM user_platform_roles_reserve")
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
    assert roles["tpl:LAWYER"]["eds.projects"] == "full"  # LAWYER-PROJECTS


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


def _seed_holder(conn: psycopg.Connection, email: str, set_id: int, access: dict[str, str]) -> int:
    """Manager holder as DOST-2 leaves it: a set link in the reserve and a personal row copy."""
    row = conn.execute(
        "INSERT INTO users (email, password_hash, full_name) VALUES (%s, 'x', %s) RETURNING id",
        (email, email),
    ).fetchone()
    assert row is not None
    user_id = int(row[0])
    conn.execute(
        "INSERT INTO user_platform_roles_reserve (user_id, role_id) VALUES (%s, %s)",
        (user_id, set_id),
    )
    personal = conn.execute(
        "INSERT INTO platform_roles (code, name, is_system, kind, owner_user_id, access, "
        "restricted_fields) VALUES (NULL, %s, false, 'personal', %s, %s, %s) RETURNING id",
        (f"personal:{user_id}", user_id, Jsonb(access), Jsonb([])),
    ).fetchone()
    assert personal is not None
    conn.execute(
        "INSERT INTO user_platform_roles (user_id, role_id) VALUES (%s, %s)",
        (user_id, personal[0]),
    )
    for resource, action in sorted(crm_policies(access)):
        conn.execute(
            "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', %s, 'crm', %s, %s)",
            (role_subject(int(personal[0])), resource, action),
        )
    return user_id


def _personal(conn: psycopg.Connection, user_id: int) -> tuple[str | None, int]:
    row = conn.execute(
        "SELECT access->>'eds.projects', version FROM platform_roles "
        "WHERE kind = 'personal' AND owner_user_id = %s",
        (user_id,),
    ).fetchone()
    assert row is not None
    return row[0], int(row[1])


async def _verify(settings: Settings) -> list[str]:
    engine = db.create_engine(settings)
    try:
        async with db.create_session_factory(engine)() as session:
            return await verify(session)
    finally:
        await engine.dispose()


def _reset(conn: psycopg.Connection) -> None:
    conn.execute("DELETE FROM users WHERE email LIKE '%@cr.test'")
    conn.execute("DELETE FROM platform_roles WHERE kind = 'personal' AND owner_user_id IS NULL")
    conn.execute("DELETE FROM casbin_rule WHERE v0 LIKE 'pr:%'")


def test_holders_personal_rows_follow_the_set_and_admin_choice_is_kept(
    alembic_config: Config, live_settings: Settings
) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, f"{REVISION}-1")
    matrix = {"crm.leads": "full", "eds.projects": "read"}
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        _reset(conn)
        _put(conn, "tpl:MANAGER", matrix)
        manager = conn.execute("SELECT id FROM platform_roles WHERE code = 'tpl:MANAGER'")
        set_id = int(manager.fetchone()[0])  # type: ignore[index]
        for resource, action in sorted(crm_policies(matrix)):  # the set's own casbin rules
            conn.execute(
                "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', %s, 'crm', %s, %s)",
                (role_subject(set_id), resource, action),
            )
        holder = _seed_holder(conn, "holder@cr.test", set_id, matrix)
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _personal(conn, holder) == ("full", 2)
    # "personal row = sets" holds: no "channel ... differs" for the holder. `verify` reads users
    # through the ORM model, so the schema goes to head first (later columns of `users`).
    command.upgrade(alembic_config, "head")
    assert [p for p in asyncio.run(_verify(live_settings)) if p.startswith(f"user {holder}:")] == []
    command.downgrade(alembic_config, f"{REVISION}-1")
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _personal(conn, holder) == ("read", 3)

    # An administrator changed the set (removed the section): neither the set nor the holder's
    # personal row is touched by the migration.
    only_leads = {"crm.leads": "full"}
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        conn.execute(
            "UPDATE platform_roles SET access = %s WHERE code = 'tpl:MANAGER'",
            (Jsonb(only_leads),),
        )
        conn.execute(
            "UPDATE platform_roles SET access = %s, version = 7 "
            "WHERE kind = 'personal' AND owner_user_id = %s",
            (Jsonb(only_leads), holder),
        )
    command.upgrade(alembic_config, REVISION)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert _personal(conn, holder) == (None, 7)
        assert _level(conn, "tpl:MANAGER") is None
        _reset(conn)
    command.downgrade(alembic_config, f"{REVISION}-1")
    command.upgrade(alembic_config, "head")
