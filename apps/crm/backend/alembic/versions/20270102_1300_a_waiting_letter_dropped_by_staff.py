"""a waiting letter dropped by staff

Revision ID: 5c1d8e2a7f94
Revises: 310271a360b1
Create Date: 2027-01-02 13:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c1d8e2a7f94"
down_revision: str | Sequence[str] | None = "310271a360b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("email_log", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("email_log", sa.Column("cancelled_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_email_log_cancelled_by_users"),
        "email_log",
        "users",
        ["cancelled_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_email_log_cancelled_by_users"), "email_log", type_="foreignkey")
    op.drop_column("email_log", "cancelled_at")
    op.drop_column("email_log", "cancelled_by")
