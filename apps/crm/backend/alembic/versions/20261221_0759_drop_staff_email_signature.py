"""drop staff email_signature

SIG-1: the free-text letter signature of a profile is gone, one builder of CRM signs every letter
(documents-standard section 9). The column held text typed by hand that no letter used since
MAIL-SIG-1; the downgrade brings the (empty) column back.

Revision ID: ec4eddd20d20
Revises: 5b1d8e3a7c92
Create Date: 2026-12-21 07:59:09.787296+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ec4eddd20d20"
down_revision: str | Sequence[str] | None = "5b1d8e3a7c92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("users", "email_signature")


def downgrade() -> None:
    op.add_column("users", sa.Column("email_signature", sa.Text(), nullable=True))
