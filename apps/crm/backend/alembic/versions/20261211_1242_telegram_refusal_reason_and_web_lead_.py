"""Telegram refusal reason and the web-request signal key (TG-SIGNAL-FALLBACK).

* `users.tg_dm_failed_reason` - why Telegram refused a personal message (`not_started`, `blocked`,
  `other`); set and cleared together with `tg_dm_failed_at`. Existing marks keep no reason.
* a partial unique index on `staff_notifications (user_id, notice_key)` for the web-request signal
  kinds: one bell row per recipient and event, so a repeated job does not duplicate the fallback.

Revision ID: 78ab48860411
Revises: 9fe450958be7
Create Date: 2026-12-11 12:42:17.338128+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "78ab48860411"
down_revision: str | Sequence[str] | None = "9fe450958be7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("tg_dm_failed_reason", sa.String(length=16), nullable=True))
    op.create_index(
        "uq_staff_notifications_web_lead_key",
        "staff_notifications",
        ["user_id", "notice_key"],
        unique=True,
        postgresql_where=sa.text("kind IN ('web_lead', 'web_lead_overdue')"),
    )


def downgrade() -> None:
    op.drop_index("uq_staff_notifications_web_lead_key", table_name="staff_notifications")
    op.drop_column("users", "tg_dm_failed_reason")
