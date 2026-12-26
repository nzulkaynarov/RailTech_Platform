"""count of wrong codes on users

Revision ID: 761a4810e220
Revises: 5b1d8e3a7c92
Create Date: 2026-12-26 15:24:53.884326+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "761a4810e220"
down_revision: str | Sequence[str] | None = "5b1d8e3a7c92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("failed_codes", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("users", "failed_codes")
