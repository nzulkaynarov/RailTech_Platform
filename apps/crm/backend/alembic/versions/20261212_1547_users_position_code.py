"""Staff position code (DM-POSITIONS-1, expand).

* `users.position_code` - the code of the value in the ERP staff-position dictionary
  (PTY-15, DIC-staff_position), nullable. The text column `users.position` stays: it keeps
  the Russian name as a snapshot of a chosen value and the text of everyone who has no code
  yet (the move is done on the screen: the "not from the dictionary" queue). No initial
  values: the company fills the dictionary in ERP.
* Idempotent; downgrade drops the column, the text stays.

Revision ID: 8456f548bd5d
Revises: c2916dfdbdac
Create Date: 2026-12-12 15:47:48.688693+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "8456f548bd5d"
down_revision: str | Sequence[str] | None = "c2916dfdbdac"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS position_code VARCHAR(50)")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS position_code")
