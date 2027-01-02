"""refusal of a letter and its resend

Revision ID: 310271a360b1
Revises: 761a4810e220
Create Date: 2027-01-01 22:21:31.673040+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "310271a360b1"
down_revision: str | Sequence[str] | None = "761a4810e220"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("email_log", sa.Column("refusal_reason", sa.String(length=32), nullable=True))
    op.add_column("email_log", sa.Column("resent_from", sa.BigInteger(), nullable=True))
    op.add_column("email_log", sa.Column("bounce_address", sa.String(length=320), nullable=True))
    op.create_index(op.f("ix_email_log_resent_from"), "email_log", ["resent_from"])


def downgrade() -> None:
    op.drop_index(op.f("ix_email_log_resent_from"), table_name="email_log")
    op.drop_column("email_log", "bounce_address")
    op.drop_column("email_log", "resent_from")
    op.drop_column("email_log", "refusal_reason")
