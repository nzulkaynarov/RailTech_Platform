"""Index of the letters linked to a lead (CONV-1).

The lead conversation shows every inbound letter with `inbound_mail.lead_id` (root and thread
children). The thread is read on each opening of the card, so the lookup gets a partial index.
Idempotent; downgrade drops the index.

Revision ID: 54a3692f8f5e
Revises: dd2eeb8206a9
Create Date: 2026-12-16 17:09:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "54a3692f8f5e"
down_revision: str | Sequence[str] | None = "dd2eeb8206a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_inbound_mail_lead_id ON inbound_mail (lead_id) "
        "WHERE lead_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_inbound_mail_lead_id")
