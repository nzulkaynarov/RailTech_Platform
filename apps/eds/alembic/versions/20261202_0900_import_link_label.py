"""ИМП-1б-2 (ADR-0034 §4 п. 3, §6): название и «где открывается» у ссылки импорта на созданную запись.

Аддитивная миграция: две необязательные колонки `import_links.label` и `import_links.parent_ref`. Прежние строки остаются
с пустыми значениями (подпись по виду записи, без перехода). Downgrade убирает колонки.

Revision ID: afc1f1d7ad1f
Revises: b3b4ec369607
Create Date: 2026-12-02 09:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "afc1f1d7ad1f"
down_revision: str | Sequence[str] | None = "b3b4ec369607"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("import_links", sa.Column("label", sa.String(length=200), nullable=True))
    op.add_column("import_links", sa.Column("parent_ref", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("import_links", "parent_ref")
    op.drop_column("import_links", "label")
