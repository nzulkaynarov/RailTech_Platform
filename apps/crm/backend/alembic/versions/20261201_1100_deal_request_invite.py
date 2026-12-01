"""deals.request_invite (PARTNER-GUARD): the staff switch «invite to the cabinet» of a request.

`false` — the client is handed over and the request goes on, but the cabinet invitation is not
sent (the company already has a partner application). Additive, default `true`: old rows and
every other path behave as before.

Revision ID: 4136f4cac1b2
Revises: a8c3e51f7d20
Create Date: 2026-12-01 11:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4136f4cac1b2"
down_revision: str | Sequence[str] | None = "a8c3e51f7d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deals",
        sa.Column("request_invite", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("deals", "request_invite")
