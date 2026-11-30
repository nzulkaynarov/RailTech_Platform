"""ПОХ-1: индекс `file_versions.sha256` для правила «тот же файл» блока «Похоже на».

Правило ищет по контрольной сумме при каждом открытии карточки.

Revision ID: 3626e4d134d9
Revises: b00c9b750a79
Create Date: 2026-11-30 10:34:55.943865+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "3626e4d134d9"
down_revision: str | Sequence[str] | None = "b00c9b750a79"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_file_versions_sha256", "file_versions", ["sha256"])


def downgrade() -> None:
    op.drop_index("ix_file_versions_sha256", table_name="file_versions")
