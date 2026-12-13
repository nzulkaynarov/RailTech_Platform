"""SET-01 (DM-NUMBERING-1, «расширить»): `number_labels.source_at` — время события ERP, которым записана строка.
Откат убирает колонку; обозначения и шаблоны остаются.

Revision ID: 5b7e1d90c3a4
Revises: afc1f1d7ad1f
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b7e1d90c3a4"
down_revision: str | Sequence[str] | None = "afc1f1d7ad1f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("number_labels", sa.Column("source_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("number_labels", "source_at")
