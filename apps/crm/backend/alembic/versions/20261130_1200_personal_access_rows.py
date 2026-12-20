"""personal access rows (ДОСТ-2, срез 3, ADR-0033): one `platform_roles` row per employee.

Что делает (снимок раздел в раздел, права никого не меняются):
- `platform_roles.kind` (`set` | `personal`) и `owner_user_id`; имена уникальны только у наборов;
- `users.is_platform_owner` (пометка владельца платформы) и `users.applied_set_id`;
- резервная таблица `user_platform_roles_reserve` — прежние связи «сотрудник — набор»;
- каждому сотруднику с ролями Платформы — личная строка (`personal:<id>`): матрица — максимум по
  разделу и объединение полей его наборов; `user_platform_roles` ссылается только на неё; правила
  casbin `pr:<id>` строки — объединение правил его наборов (те же пары);
- держатели системной роли `ADMIN` получают пометку владельца; `applied_set_id` — набор, если он
  один.
Перед переносом системные строки ADMIN и DIRECTOR сверяются с замороженной копией каталога:
при расхождении миграция останавливается с перечнем разделов.
Миграция не ставит провижининг и не выпускает событий: действующие права те же. Сотрудники без ролей
Платформы строки не получают (их права — от базовой роли CRM; пустая строка отключила бы их).
Downgrade возвращает связи с наборами из резерва (в том числе правки после переноса), удаляет личные
строки и их правила casbin, снимает столбцы и таблицу.

Revision ID: d41a7c5e9b36
Revises: b3c91f6a4d28
Create Date: 2026-11-30 12:00:00.000000+00:00
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "d41a7c5e9b36"
down_revision: str | Sequence[str] | None = "b3c91f6a4d28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_GRANTED_LATER = frozenset({"crm.leads.override"})
_RANK = {"read": 1, "full": 2}

# Каталог системных ролей на этой ревизии (замороженная копия): сверка до переноса.
_SYSTEM_CATALOG: dict[str, tuple[dict[str, str], list[str]]] = {
    "ADMIN": (
        {
            "admin": "full",
            "admin.system": "full",
            "company.settings": "full",
            "dashboard.queue": "full",
            "chats.internal": "full",
            "eds.memo.create": "full",
            "eds.signing.manage": "full",
        },
        [],
    ),
    "DIRECTOR": (
        {
            "dashboard.queue": "full",
            "dashboard.summary": "full",
            "crm.mail": "read",
            "crm.leads": "read",
            "crm.clients": "full",
            "eds.inbox": "full",
            "eds.inbox.register": "full",
            "eds.drafts": "full",
            "eds.projects": "full",
            "eds.payments": "read",
            "eds.memo.create": "full",
            "eds.memo.approve": "full",
            "erp.calc": "full",
            "erp.calc.goods": "full",
            "erp.calc.services": "full",
            "erp.stock": "full",
            "chats.internal": "full",
            "chats.external": "read",
            "company.settings": "full",
            "admin": "read",
        },
        ["cost_margin", "supplier_prices"],
    ),
}


def check_system_rows(conn: Any) -> None:
    """Системные строки базы = каталог; иначе остановка (research §6), а не копия базы."""
    problems: list[str] = []
    for code, (access, fields) in _SYSTEM_CATALOG.items():
        row = conn.execute(
            sa.text("SELECT access, restricted_fields FROM platform_roles WHERE code = :code"),
            {"code": code},
        ).first()
        if row is None:
            problems.append(f"{code}: row is missing")
            continue
        # Sections that a LATER migration grants to a system role (RESP-1) do not exist in a real
        # database at this revision; a test that seeds the live catalog has them: skip only those.
        db_access = {k: v for k, v in dict(row.access).items() if k not in _GRANTED_LATER}
        db_fields = list(row.restricted_fields)
        sections = sorted(
            r for r in set(access) | set(db_access) if access.get(r) != db_access.get(r)
        )
        if sections:
            problems.append(f"{code}: sections differ: {', '.join(sections)}")
        if set(fields) != set(db_fields):
            problems.append(
                f"{code}: restricted fields differ: {sorted(set(fields) ^ set(db_fields))}"
            )
    if problems:
        raise RuntimeError(
            "personal rows move stopped: system roles in the database differ from the catalog "
            "(" + "; ".join(problems) + "). Bring the rows to the catalog and run again."
        )


def _merge(rows: Sequence[Any]) -> tuple[dict[str, str], list[str]]:
    """Максимум по разделу (full > read) и объединение полей (порядок — по первому вхождению)."""
    access: dict[str, str] = {}
    fields: list[str] = []
    for row in rows:
        for resource, level in row.access.items():
            if _RANK.get(level, 0) > _RANK.get(access.get(resource, ""), 0):
                access[resource] = level
        for name in row.restricted_fields:
            if name not in fields:
                fields.append(name)
    return access, fields


def upgrade() -> None:
    check_system_rows(op.get_bind())
    op.add_column(
        "platform_roles",
        sa.Column("kind", sa.String(length=12), server_default=sa.text("'set'"), nullable=False),
    )
    op.add_column("platform_roles", sa.Column("owner_user_id", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        op.f("ck_platform_roles_kind"), "platform_roles", "kind IN ('set', 'personal')"
    )
    op.create_check_constraint(
        op.f("ck_platform_roles_owner"),
        "platform_roles",
        "(kind = 'personal') = (owner_user_id IS NOT NULL)",
    )
    op.create_foreign_key(
        op.f("fk_platform_roles_owner_user_id_users"),
        "platform_roles",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute("DROP INDEX uq_platform_roles_lower_name")
    op.execute(
        "CREATE UNIQUE INDEX uq_platform_roles_lower_name ON platform_roles (lower(name)) "
        "WHERE kind = 'set'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_platform_roles_owner ON platform_roles (owner_user_id) "
        "WHERE kind = 'personal'"
    )
    op.add_column(
        "users",
        sa.Column(
            "is_platform_owner", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column("users", sa.Column("applied_set_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_users_applied_set_id_platform_roles"),
        "users",
        "platform_roles",
        ["applied_set_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "user_platform_roles_reserve",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("granted_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_platform_roles_reserve_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["platform_roles.id"],
            name=op.f("fk_user_platform_roles_reserve_role_id_platform_roles"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"],
            ["users.id"],
            name=op.f("fk_user_platform_roles_reserve_granted_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("user_id", "role_id", name=op.f("pk_user_platform_roles_reserve")),
    )
    op.create_index(
        "ix_user_platform_roles_reserve_role_id", "user_platform_roles_reserve", ["role_id"]
    )

    conn = op.get_bind()
    conn.execute(
        sa.text(
            "INSERT INTO user_platform_roles_reserve (user_id, role_id, granted_by, granted_at) "
            "SELECT user_id, role_id, granted_by, granted_at FROM user_platform_roles"
        )
    )
    users = conn.execute(
        sa.text("SELECT DISTINCT user_id FROM user_platform_roles ORDER BY user_id")
    ).scalars()
    for user_id in list(users):
        held = conn.execute(
            sa.text(
                "SELECT r.id, r.code, r.access, r.restricted_fields FROM platform_roles r "
                "JOIN user_platform_roles_reserve h ON h.role_id = r.id "
                "WHERE h.user_id = :uid ORDER BY r.id"
            ),
            {"uid": user_id},
        ).all()
        access, fields = _merge(held)
        personal_id = conn.execute(
            sa.text(
                "INSERT INTO platform_roles (code, name, description, is_system, access, "
                "restricted_fields, kind, owner_user_id) "
                "VALUES (NULL, :name, '', false, CAST(:access AS jsonb), "
                "CAST(:fields AS jsonb), 'personal', :uid) RETURNING id"
            ),
            {
                "name": f"personal:{user_id}",
                "access": _json(access),
                "fields": _json(fields),
                "uid": user_id,
            },
        ).scalar_one()
        conn.execute(
            sa.text("DELETE FROM user_platform_roles WHERE user_id = :uid"), {"uid": user_id}
        )
        conn.execute(
            sa.text(
                "INSERT INTO user_platform_roles (user_id, role_id, granted_by, granted_at) "
                "SELECT :uid, :pid, "
                "(SELECT granted_by FROM user_platform_roles_reserve WHERE user_id = :uid "
                " ORDER BY granted_at DESC, role_id LIMIT 1), "
                "(SELECT min(granted_at) FROM user_platform_roles_reserve WHERE user_id = :uid)"
            ),
            {"uid": user_id, "pid": personal_id},
        )
        # Правила casbin личной строки — объединение правил наборов: пары те же.
        conn.execute(
            sa.text(
                "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) "
                "SELECT DISTINCT 'p', :subject, c.v1, c.v2, c.v3 FROM casbin_rule c "
                "WHERE c.ptype = 'p' AND c.v0 IN "
                "(SELECT 'pr:' || role_id FROM user_platform_roles_reserve WHERE user_id = :uid)"
            ),
            {"subject": f"pr:{personal_id}", "uid": user_id},
        )
        is_owner = any(row.code == "ADMIN" for row in held)
        conn.execute(
            sa.text(
                "UPDATE users SET is_platform_owner = :owner, applied_set_id = :applied "
                "WHERE id = :uid"
            ),
            {
                "owner": is_owner,
                "applied": held[0].id if len(held) == 1 else None,
                "uid": user_id,
            },
        )


def _json(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "DELETE FROM casbin_rule WHERE ptype = 'p' AND v0 IN "
            "(SELECT 'pr:' || id FROM platform_roles WHERE kind = 'personal')"
        )
    )
    conn.execute(sa.text("DELETE FROM user_platform_roles"))
    conn.execute(
        sa.text(
            "INSERT INTO user_platform_roles (user_id, role_id, granted_by, granted_at) "
            "SELECT user_id, role_id, granted_by, granted_at FROM user_platform_roles_reserve"
        )
    )
    conn.execute(sa.text("UPDATE users SET applied_set_id = NULL"))
    conn.execute(sa.text("DELETE FROM platform_roles WHERE kind = 'personal'"))
    op.drop_index(
        "ix_user_platform_roles_reserve_role_id", table_name="user_platform_roles_reserve"
    )
    op.drop_table("user_platform_roles_reserve")
    op.drop_constraint(op.f("fk_users_applied_set_id_platform_roles"), "users", type_="foreignkey")
    op.drop_column("users", "applied_set_id")
    op.drop_column("users", "is_platform_owner")
    op.execute("DROP INDEX uq_platform_roles_owner")
    op.execute("DROP INDEX uq_platform_roles_lower_name")
    op.execute("CREATE UNIQUE INDEX uq_platform_roles_lower_name ON platform_roles (lower(name))")
    op.drop_constraint(
        op.f("fk_platform_roles_owner_user_id_users"), "platform_roles", type_="foreignkey"
    )
    op.drop_constraint(op.f("ck_platform_roles_owner"), "platform_roles", type_="check")
    op.drop_constraint(op.f("ck_platform_roles_kind"), "platform_roles", type_="check")
    op.drop_column("platform_roles", "owner_user_id")
    op.drop_column("platform_roles", "kind")
