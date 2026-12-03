"""Inbound mail import link (L2, ADR-0034 section 4 item 5): a letter handed to the one import
register.

`import_id` is assigned by CRM when a clerk presses "Import" on the letter; it is the permanent key
of the link
(unique, a repeat press returns the same value and never opens a second import). `import_number` is
the number the
person sees, set from `eds.import.registered`. Existing letters keep NULL: they were taken before
the origin was kept.

Revision ID: f7273bfc38d2
Revises: 06406b949719
Create Date: 2026-12-03 00:24:21.270640+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7273bfc38d2"
down_revision: str | Sequence[str] | None = "06406b949719"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("inbound_mail", sa.Column("import_id", sa.Uuid(), nullable=True))
    op.add_column("inbound_mail", sa.Column("import_number", sa.String(length=64), nullable=True))
    op.add_column("inbound_mail", sa.Column("import_by", sa.BigInteger(), nullable=True))
    op.add_column("inbound_mail", sa.Column("import_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_inbound_mail_import_by_users",
        "inbound_mail",
        "users",
        ["import_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("uq_inbound_mail_import_id", "inbound_mail", ["import_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_inbound_mail_import_id", table_name="inbound_mail")
    op.drop_constraint("fk_inbound_mail_import_by_users", "inbound_mail", type_="foreignkey")
    op.drop_column("inbound_mail", "import_at")
    op.drop_column("inbound_mail", "import_by")
    op.drop_column("inbound_mail", "import_number")
    op.drop_column("inbound_mail", "import_id")
