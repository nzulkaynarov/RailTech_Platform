"""RESP-2: `employees.is_service` — служебная учётная запись из `identity.user.*` (копия признака CRM).

Служебную запись (тестовый или технический вход) не предлагают человеком в списках выбора и «кто может», не назначают
исполнителем или подписантом, ей не шлют колокольчики. Колонка заполняется снимками CRM: после выкладки воркер CRM сам
переопубликует всех сотрудников (отпечаток каталога, `identity_catalog_state`) — отдельного переноса данных нет.
Откат убирает колонку.

Revision ID: 4911cca19f5b
Revises: 4e0979f6d734
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4911cca19f5b"
down_revision: str | Sequence[str] | None = "4e0979f6d734"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("employees", sa.Column("is_service", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    op.drop_column("employees", "is_service")
