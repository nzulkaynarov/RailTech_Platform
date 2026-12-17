"""Director: «Чужие лиды» — распоряжаться лидами коллег (RESP-1, решение владельца 2026-12-16).

The system role `DIRECTOR` gets `crm.leads.override: full` (take a colleague's lead, hand it over,
answer the client for the owner). A role where the section is already set (an administrator did it
by hand) is left alone. The catalog `platform-rbac.yaml` carries the same grant in this PR.

The personal rows of the Director holders are changed in the same migration (they are what `/me`,
the lead rules of CRM and the other systems read since DOST-2): a holder who has no such section
gets `full`. Downgrade removes the section where it is still `full` from the role and from the
personal rows of its holders who do not get it from another set they hold.

Revision ID: 5b1d8e3a7c92
Revises: 54a3692f8f5e
Create Date: 2026-12-17 04:24:00.000000+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "5b1d8e3a7c92"
down_revision: str | Sequence[str] | None = "54a3692f8f5e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UP = """
WITH granted AS (
    UPDATE platform_roles
    SET access = access || '{"crm.leads.override": "full"}'::jsonb,
        version = version + 1
    WHERE code = 'DIRECTOR' AND access->>'crm.leads.override' IS NULL
    RETURNING id
)
UPDATE platform_roles p
SET access = p.access || '{"crm.leads.override": "full"}'::jsonb,
    version = p.version + 1
FROM user_platform_roles_reserve h
JOIN granted g ON g.id = h.role_id
WHERE p.kind = 'personal' AND p.owner_user_id = h.user_id
  AND p.access->>'crm.leads.override' IS NULL
"""
_DOWN = """
WITH revoked AS (
    UPDATE platform_roles
    SET access = access - 'crm.leads.override',
        version = version + 1
    WHERE code = 'DIRECTOR' AND access->>'crm.leads.override' = 'full'
    RETURNING id
)
UPDATE platform_roles p
SET access = p.access - 'crm.leads.override',
    version = p.version + 1
FROM user_platform_roles_reserve h
JOIN revoked r ON r.id = h.role_id
WHERE p.kind = 'personal' AND p.owner_user_id = h.user_id
  AND p.access->>'crm.leads.override' = 'full'
  AND NOT EXISTS (
      SELECT 1 FROM user_platform_roles_reserve h2
      JOIN platform_roles s ON s.id = h2.role_id
      WHERE h2.user_id = h.user_id AND s.id <> r.id AND s.access->>'crm.leads.override' = 'full'
  )
"""


def upgrade() -> None:
    op.execute(_UP)


def downgrade() -> None:
    op.execute(_DOWN)
