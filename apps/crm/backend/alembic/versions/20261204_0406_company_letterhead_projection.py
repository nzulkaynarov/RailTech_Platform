"""Company letterhead projection (MAIL-SIG-1): last `erp.letterhead.updated` snapshot.

Additive: one new table, downgrade drops it

Revision ID: b1bc6ac5829c
Revises: f7273bfc38d2
Create Date: 2026-12-04 04:06:28.115252+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b1bc6ac5829c"
down_revision: str | Sequence[str] | None = "f7273bfc38d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "company_letterhead",
        sa.Column("erp_company_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("letterhead", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("erp_company_id", name=op.f("pk_company_letterhead")),
    )
    op.execute(
        "CREATE TRIGGER trg_company_letterhead_updated_at BEFORE UPDATE ON company_letterhead "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_company_letterhead_updated_at ON company_letterhead")
    op.drop_table("company_letterhead")
