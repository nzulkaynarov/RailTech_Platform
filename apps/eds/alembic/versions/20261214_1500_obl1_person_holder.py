"""OBL-1a: проекция «человек» (PTY-16) и полномочие подписи человека без учётной записи.

Таблица `people` — снимок человека ERP по `erp.person.upserted` (ключ, имя, связи; без e-mail и телефона).
`signing_authorities.erp_person_id` — держатель без учётной записи; `crm_user_id` необязателен, ровно одно из двух
задано (CHECK). Откат: полномочия людей без учётной записи удаляются вместе с журналом (CASCADE) — иначе вернуть
NOT NULL нельзя; таблица `people` удаляется.

Revision ID: 4e0979f6d734
Revises: 5b7e1d90c3a4
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "4e0979f6d734"
down_revision: str | Sequence[str] | None = "5b7e1d90c3a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "people",
        sa.Column("erp_person_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "links", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("erp_person_id", name=op.f("pk_people")),
    )
    op.add_column("signing_authorities", sa.Column("erp_person_id", sa.BigInteger(), nullable=True))
    op.alter_column("signing_authorities", "crm_user_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        op.f("ck_signing_authorities_holder_exactly_one"),
        "signing_authorities",
        "(crm_user_id IS NULL) <> (erp_person_id IS NULL)",
    )
    op.create_index("ix_signing_authorities_person", "signing_authorities", ["erp_person_id", "valid_from"])


def downgrade() -> None:
    op.drop_index("ix_signing_authorities_person", table_name="signing_authorities")
    op.drop_constraint(op.f("ck_signing_authorities_holder_exactly_one"), "signing_authorities", type_="check")
    op.execute("DELETE FROM signing_authorities WHERE crm_user_id IS NULL")
    op.alter_column("signing_authorities", "crm_user_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_column("signing_authorities", "erp_person_id")
    op.drop_table("people")
