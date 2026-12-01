"""deals.request_contact_decision (CONTACT-DECISION): the manager's choice of the request contact.

`existing` — the manager picked a contact of the client; `new_person` — a contact made by this
request. Additive nullable; old rows stay NULL and go to ERP without a decision, as before.

Revision ID: a8c3e51f7d20

Create Date: 2026-12-01 10:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a8c3e51f7d20"
down_revision: str | Sequence[str] | None = "338feccfae7a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deals", sa.Column("request_contact_decision", sa.String(length=16), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_deals_request_contact_decision"),
        "deals",
        "request_contact_decision IS NULL "
        "OR request_contact_decision IN ('existing', 'new_person')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_deals_request_contact_decision"), "deals", type_="check")
    op.drop_column("deals", "request_contact_decision")
