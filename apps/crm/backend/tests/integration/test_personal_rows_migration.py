"""Миграция «личные строки прав» (ДОСТ-2, срез 3, ADR-0033 п. 8): права никого не меняются.

Посев на ревизии до миграции: каждая роль каталога, пары ролей, своя роль с полем, отключённый,
служебный, без ERP, без ролей. Сравнивается каждый канал «до» (по наборам) и «после» (по личной
строке): пары casbin, базовая роль CRM, роль и права ERP, права EDS, опубликованные разделы,
матрица и поля, обязательность второго фактора. Миграция не ставит провижининг и не выпускает
событий; downgrade возвращает связи с наборами.
"""

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg.types.json import Jsonb

from app.cli.verify_personal_rows import Channels, channels_of
from app.config import Settings
from app.domain.platform_roles import crm_policies, default_roles, role_subject
from app.models.platform_roles import PlatformRole

pytestmark = pytest.mark.integration
BEFORE = "b3c91f6a4d28"

# Кто какие наборы держит (код набора; `own` — своя роль со скрытым полем).
HOLDERS: dict[str, list[str]] = {
    "admin": ["ADMIN"],
    "director": ["DIRECTOR"],
    "mgr_acc": ["tpl:MANAGER", "tpl:ACCOUNTANT"],
    "dir_sup": ["DIRECTOR", "tpl:SUPPLY"],
    "admin_mgr": ["ADMIN", "tpl:MANAGER"],
    "engineer": ["tpl:ENGINEER"],
    "own": ["own"],
    "own_mgr": ["own", "tpl:MANAGER"],
    "off": ["tpl:MANAGER"],
    "service": ["tpl:SUPPLY"],
    "no_erp": ["tpl:ENGINEER"],
}


def _seed(conn: psycopg.Connection) -> dict[str, int]:
    # Не TRUNCATE ... CASCADE: он унёс бы и роли (ссылки `created_by`) вместе с каталогом.
    conn.execute("DELETE FROM users")
    conn.execute("DELETE FROM platform_roles WHERE code IS NULL")  # свои роли прошлых прогонов
    conn.execute("DELETE FROM casbin_rule WHERE v0 LIKE 'pr:%'")
    conn.execute("TRUNCATE audit_log, procrastinate_jobs, rt_bus_outbox RESTART IDENTITY CASCADE")
    for row in default_roles():  # каталог на месте (прежние прогоны могли его унести)
        conn.execute(
            "INSERT INTO platform_roles (code, name, description, is_system, access,"
            " restricted_fields) VALUES (%s, %s, '', %s, %s, %s) ON CONFLICT (code) DO UPDATE"
            " SET access = EXCLUDED.access, restricted_fields = EXCLUDED.restricted_fields",
            (
                row["code"],
                row["name"],
                row["is_system"],
                Jsonb(row["access"]),
                Jsonb(row["restricted_fields"]),
            ),
        )
    conn.execute(
        "INSERT INTO platform_roles (code, name, description, is_system, access, restricted_fields)"
        " VALUES (NULL, 'Own', '', false, "
        '\'{"eds.payments": "read", "crm.leads": "full"}\'::jsonb, \'["totals_only"]\'::jsonb)'
    )
    role_id: dict[str, int] = dict(
        conn.execute("SELECT coalesce(code, 'own'), id FROM platform_roles").fetchall()
    )
    # Правила casbin наборов, как их держит приложение (по матрице набора).
    for rid in role_id.values():
        access = conn.execute("SELECT access FROM platform_roles WHERE id = %s", (rid,)).fetchone()
        assert access is not None
        for resource, action in sorted(crm_policies(access[0])):
            conn.execute(
                "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', %s, 'crm', %s, %s)",
                (role_subject(rid), resource, action),
            )
    ids: dict[str, int] = {}
    for name, codes in HOLDERS.items():
        created = conn.execute(
            "INSERT INTO users (email, password_hash, full_name, is_active, is_service,"
            " platform_access) VALUES (%s, 'x', %s, %s, %s, %s::jsonb) RETURNING id",
            (
                f"{name}@x.uz",
                name,
                name != "off",
                name == "service",
                '["crm"]' if name == "no_erp" else '["crm", "erp"]',
            ),
        ).fetchone()
        assert created is not None
        ids[name] = int(created[0])
        for code in codes:
            conn.execute(
                "INSERT INTO user_platform_roles (user_id, role_id) VALUES (%s, %s)",
                (ids[name], role_id[code]),
            )
    # Без ролей Платформы: права — от базовой роли CRM, личной строки быть не должно.
    base = conn.execute(
        "INSERT INTO users (email, password_hash, full_name) VALUES ('base@x.uz', 'x', 'base')"
        " RETURNING id"
    ).fetchone()
    assert base is not None
    ids["base"] = int(base[0])
    return ids


def _roles(conn: psycopg.Connection, user_id: int) -> list[PlatformRole]:
    rows = conn.execute(
        "SELECT r.id, r.code, r.is_system, r.access, r.restricted_fields FROM platform_roles r "
        "JOIN user_platform_roles h ON h.role_id = r.id WHERE h.user_id = %s ORDER BY r.id",
        (user_id,),
    ).fetchall()
    return [
        PlatformRole(
            id=i, code=c, name=str(i), is_system=s, access=a, restricted_fields=f, description=""
        )
        for i, c, s, a, f in rows
    ]


def _channels(
    conn: psycopg.Connection, roles: list[PlatformRole], *, owner: bool, active: bool
) -> Channels:
    subjects = [role_subject(r.id) for r in roles]
    pairs = conn.execute(
        "SELECT v2, v3 FROM casbin_rule WHERE ptype = 'p' AND v0 = ANY(%s)", (subjects,)
    ).fetchall()
    return channels_of(roles, frozenset(pairs), is_owner=owner, is_active=active)


def test_every_channel_is_the_same_after_the_move_and_downgrade_brings_the_sets_back(
    alembic_config: Config, live_settings: Settings
) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, BEFORE)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        ids = _seed(conn)
        before = {}
        for name, uid in ids.items():
            if name == "base":
                continue
            roles = _roles(conn, uid)
            before[name] = _channels(
                conn,
                roles,
                owner=any(r.code == "ADMIN" for r in roles),
                active=name != "off",
            )
        links_before = conn.execute(
            "SELECT user_id, role_id FROM user_platform_roles ORDER BY 1, 2"
        ).fetchall()
        jobs_before = conn.execute("SELECT count(*) FROM procrastinate_jobs").fetchone()
        outbox_before = conn.execute("SELECT count(*) FROM rt_bus_outbox").fetchone()
        sets_before = conn.execute("SELECT id, access FROM platform_roles ORDER BY id").fetchall()

    command.upgrade(alembic_config, "head")

    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        for name, uid in ids.items():
            owner, applied = conn.execute(
                "SELECT is_platform_owner, applied_set_id FROM users WHERE id = %s", (uid,)
            ).fetchone() or (None, None)
            personal = _roles(conn, uid)
            if name == "base":
                assert personal == []  # без ролей Платформы личной строки нет
                assert (owner, applied) == (False, None)
                continue
            assert len(personal) == 1  # одна личная строка вместо наборов
            kind = conn.execute(
                "SELECT kind, owner_user_id FROM platform_roles WHERE id = %s", (personal[0].id,)
            ).fetchone()
            assert kind == ("personal", uid)
            assert owner is (name in ("admin", "admin_mgr"))
            assert (applied is not None) == (len(HOLDERS[name]) == 1)
            after = _channels(conn, personal, owner=bool(owner), active=name != "off")
            assert after == before[name], name
        # Миграция не ставит провижининг и не выпускает событий.
        assert conn.execute("SELECT count(*) FROM procrastinate_jobs").fetchone() == jobs_before
        assert conn.execute("SELECT count(*) FROM rt_bus_outbox").fetchone() == outbox_before
        # Наборы не тронуты.
        sets_after = conn.execute(
            "SELECT id, access FROM platform_roles WHERE kind = 'set' ORDER BY id"
        ).fetchall()
        assert sets_after == sets_before

    command.downgrade(alembic_config, BEFORE)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        assert (
            conn.execute(
                "SELECT user_id, role_id FROM user_platform_roles ORDER BY 1, 2"
            ).fetchall()
            == links_before
        )
        assert conn.execute(
            "SELECT count(*) FROM platform_roles WHERE name LIKE 'personal:%'"
        ).fetchone() == (0,)
    command.upgrade(alembic_config, "head")


def test_the_move_stops_when_a_system_row_differs_from_the_catalog(
    alembic_config: Config, live_settings: Settings
) -> None:
    """ADMIN в базе разошёлся с каталогом: миграция падает с перечнем разделов, ничего не меняя."""
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, BEFORE)
    with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
        _seed(conn)
        original = conn.execute("SELECT access FROM platform_roles WHERE code = 'ADMIN'").fetchone()
        assert original is not None
        drifted = {**original[0], "crm.leads": "full"}
        conn.execute(
            "UPDATE platform_roles SET access = %s WHERE code = 'ADMIN'", (Jsonb(drifted),)
        )
    try:
        with pytest.raises(RuntimeError, match=r"ADMIN: sections differ: crm\.leads"):
            command.upgrade(alembic_config, "head")
        with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
            assert conn.execute(
                "SELECT count(*) FROM platform_roles WHERE name LIKE 'personal:%'"
            ).fetchone() == (0,)
    finally:
        with psycopg.connect(live_settings.libpq_dsn, autocommit=True) as conn:
            conn.execute(
                "UPDATE platform_roles SET access = %s WHERE code = 'ADMIN'", (Jsonb(original[0]),)
            )
        command.upgrade(alembic_config, "head")
