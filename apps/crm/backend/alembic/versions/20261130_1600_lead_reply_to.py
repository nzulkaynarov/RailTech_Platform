"""leads.reply_to (КАН-1): where the web form submitter asked to be answered; additive nullable.

Revision ID: 7d2e4a91c5f3

Create Date: 2026-11-30 16:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7d2e4a91c5f3"
down_revision: str | Sequence[str] | None = "b3c91f6a4d28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("leads", sa.Column("reply_to", sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column("leads", "reply_to")
