"""staff notification notice_key (КОЛОКОЛ-1): additive nullable key; downgrade drops it.

Revision ID: b3c91f6a4d28

Create Date: 2026-11-29 10:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3c91f6a4d28"
down_revision: str | Sequence[str] | None = "ec7e70368e81"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "staff_notifications", sa.Column("notice_key", sa.String(length=128), nullable=True)
    )
    op.create_index("ix_staff_notifications_notice_key", "staff_notifications", ["notice_key"])


def downgrade() -> None:
    op.drop_index("ix_staff_notifications_notice_key", table_name="staff_notifications")
    op.drop_column("staff_notifications", "notice_key")
