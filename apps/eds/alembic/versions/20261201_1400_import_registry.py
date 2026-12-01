"""ИМП-1а (ADR-0034): реестр импортов EDS - imports, import_parts, import_links; files.import_id четвёртый владелец.

Аддитивная миграция: три новые таблицы, колонка `files.import_id` и проверка `one_owner` на четыре владельца
(прежние строки проходят: у них `import_id` пуст) и колонка `number_labels.template` (шаблон номера, ADR-0034 §2;
пусто — умолчание вида из кода). Downgrade возвращает проверку на три владельца, убирает таблицы и колонку шаблона.

Revision ID: b3b4ec369607
Revises: c41d7a9e5b02
Create Date: 2026-12-01 14:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3b4ec369607"
down_revision: str | Sequence[str] | None = "c41d7a9e5b02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = "'parsing', 'awaiting_review', 'awaiting_decision', 'done', 'unreadable', 'cancelled'"


def upgrade() -> None:
    op.create_table(
        "imports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("previous_number", sa.String(length=64), nullable=True),
        sa.Column("number_kind", sa.String(length=16), server_default="import", nullable=False),
        sa.Column("type_code", sa.String(length=64), nullable=True),
        sa.Column("type_confirmed", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("state", sa.String(length=24), server_default="parsing", nullable=False),
        sa.Column("unread_reason", sa.String(length=255), nullable=True),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("source_ref", sa.String(length=128), nullable=True),
        sa.Column("author_kind", sa.String(length=16), nullable=False),
        sa.Column("author_ref", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"state IN ({STATES})", name=op.f("ck_imports_state")),
        sa.CheckConstraint("source_kind IN ('platform', 'cabinet', 'mail')", name=op.f("ck_imports_source_kind")),
        sa.CheckConstraint("author_kind IN ('employee', 'cabinet')", name=op.f("ck_imports_author_kind")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_imports")),
        sa.UniqueConstraint("number", name=op.f("uq_imports_number")),
    )
    op.create_index(op.f("ix_imports_type_code"), "imports", ["type_code"])
    op.create_index(op.f("ix_imports_state"), "imports", ["state"])
    op.create_index(op.f("ix_imports_author_ref"), "imports", ["author_ref"])
    op.create_index("ix_imports_created_at_id", "imports", ["created_at", "id"])

    op.create_table(
        "import_parts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("file_version", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["import_id"], ["imports.id"], name=op.f("fk_import_parts_import_id_imports"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["files.id"], name=op.f("fk_import_parts_file_id_files"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_parts")),
        sa.UniqueConstraint("import_id", "position", name=op.f("uq_import_parts_import_id")),
    )
    op.create_index(op.f("ix_import_parts_import_id"), "import_parts", ["import_id"])

    op.create_table(
        "import_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("domain", sa.String(length=16), nullable=False),
        sa.Column("record_type", sa.String(length=64), nullable=False),
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["import_id"], ["imports.id"], name=op.f("fk_import_links_import_id_imports"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_links")),
        sa.UniqueConstraint("import_id", "domain", "record_type", "record_id", name=op.f("uq_import_links_import_id")),
    )
    op.create_index(op.f("ix_import_links_import_id"), "import_links", ["import_id"])

    op.add_column("number_labels", sa.Column("template", sa.String(length=64), nullable=True))

    op.add_column("files", sa.Column("import_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_files_import_id_imports"), "files", "imports", ["import_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index(op.f("ix_files_import_id"), "files", ["import_id"])
    op.drop_constraint(op.f("ck_files_one_owner"), "files", type_="check")
    op.create_check_constraint(
        op.f("ck_files_one_owner"), "files", "num_nonnulls(letter_id, document_id, instruction_id, import_id) <= 1"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_files_one_owner"), "files", type_="check")
    op.drop_table("import_links")
    op.drop_table("import_parts")
    op.execute("DELETE FROM files WHERE import_id IS NOT NULL")
    op.create_check_constraint(
        op.f("ck_files_one_owner"), "files", "num_nonnulls(letter_id, document_id, instruction_id) <= 1"
    )
    op.drop_index(op.f("ix_files_import_id"), table_name="files")
    op.drop_constraint(op.f("fk_files_import_id_imports"), "files", type_="foreignkey")
    op.drop_column("files", "import_id")
    op.drop_table("imports")
    op.drop_column("number_labels", "template")
