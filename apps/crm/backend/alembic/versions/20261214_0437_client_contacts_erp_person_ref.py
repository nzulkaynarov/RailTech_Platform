"""Reference to the ERP person on a CRM contact (PTY-16, slice 2, expand).

* `client_contacts.erp_person_id` - the person in ERP (`erp.person.upserted.v1`, `erp_person_id`),
  nullable: a contact born before ERP has the company lives without it until ERP sends the person.
  Not unique: one person has several CRM contacts (one per client).
* `client_contacts.erp_person_at` - `person.updated_at` of the last applied snapshot (an older
  snapshot is not applied).
* Index on `erp_person_id`. The copy of the person (name, phone, e-mail) stays: it is removed in
  slice 3. Idempotent; downgrade drops the index and both columns.

Revision ID: dd2eeb8206a9
Revises: 8456f548bd5d
Create Date: 2026-12-14 04:37:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "dd2eeb8206a9"
down_revision: str | Sequence[str] | None = "8456f548bd5d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE client_contacts ADD COLUMN IF NOT EXISTS erp_person_id BIGINT")
    op.execute("ALTER TABLE client_contacts ADD COLUMN IF NOT EXISTS erp_person_at TIMESTAMPTZ")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_client_contacts_erp_person_id "
        "ON client_contacts (erp_person_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_client_contacts_erp_person_id")
    op.execute("ALTER TABLE client_contacts DROP COLUMN IF EXISTS erp_person_at")
    op.execute("ALTER TABLE client_contacts DROP COLUMN IF EXISTS erp_person_id")
