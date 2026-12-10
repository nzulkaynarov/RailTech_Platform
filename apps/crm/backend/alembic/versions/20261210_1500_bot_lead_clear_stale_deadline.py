"""Leads the bot already holds lose a stale first-response deadline (WEB-LEAD-TG-BOT).

From this release a web request the bot answers after the client came to Telegram keeps its
first-response deadline, so it stays in the manager views until someone takes it
(`first_response_due_at IS NOT NULL` with `owner_mode = 'bot'`). Taking a lead and returning it to
the bot now clear the deadline. Leads that went through «take → return to the bot» before this
release still carry the old deadline; without this migration they would appear in «Без менеджера»
and «Просроченные» though a manager already handled them. Before this release no lead could be
`bot` with a live deadline (the signed link kept a web request `paused`): every such row is stale.

Downgrade does not bring the old deadlines back on purpose: the values were wrong (a manager had
already answered), and the previous code would only show them as a false «overdue» mark.

Revision ID: 9fe450958be7
Revises: e7a3b9d14c26
Create Date: 2026-12-10 15:00:00.000000+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "9fe450958be7"
down_revision: str | Sequence[str] | None = "e7a3b9d14c26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE leads SET first_response_due_at = NULL "
        "WHERE owner_mode = 'bot' AND assigned_user_id IS NULL "
        "AND first_response_due_at IS NOT NULL"
    )


def downgrade() -> None:
    """Nothing to restore: the cleared deadlines were stale (a manager had already answered)."""
    return None
