"""Merge two CRM heads left by parallel merges: leads.reply_to (КАН-1) and personal access rows.

ДОСТ-2 slice 3 and КАН-1 both branched from b3c91f6a4d28. No schema change.

Revision ID: 338feccfae7a

Create Date: 2026-11-30 18:00:00.000000+00:00
"""

from collections.abc import Sequence

revision: str = "338feccfae7a"
down_revision: str | Sequence[str] | None = ("7d2e4a91c5f3", "d41a7c5e9b36")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
