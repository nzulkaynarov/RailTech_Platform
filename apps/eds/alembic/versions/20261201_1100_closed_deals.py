"""NOT-CLIENT-TAIL: closed_deals - projection of `erp.deal.lost` (the request is closed in ERP).

Additive table, backfilled from the processed `deal.lost` events still kept in the bus inbox; downgrade drops it.

Revision ID: c41d7a9e5b02
Revises: 3626e4d134d9
Create Date: 2026-12-01 11:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c41d7a9e5b02"
down_revision: str | Sequence[str] | None = "3626e4d134d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "closed_deals",
        sa.Column("erp_deal_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("lost_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("erp_deal_id", name=op.f("pk_closed_deals")),
    )
    op.execute(
        """
        INSERT INTO closed_deals (erp_deal_id, lost_at)
        SELECT (envelope->'data'->'deal'->>'erp_deal_id')::bigint, min((envelope->>'time')::timestamptz)
        FROM rt_bus_inbox
        WHERE type = 'uz.railtech.erp.deal.lost.v1'
          AND status = 'processed'
          AND envelope->'data'->'deal'->>'erp_deal_id' IS NOT NULL
        GROUP BY 1
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("closed_deals")
