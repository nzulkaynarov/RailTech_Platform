"""Lawyer role: section "Projects" moves from read to full (LAWYER-PROJECTS).

Owner decision 2026-12-08: the lawyer leads the project contract, so the `tpl:LAWYER` role gets
`eds.projects: full` ("Работать"). Only a role that still holds the old default (`read`) is
upgraded; a role where an administrator already chose another level (or removed the section)
is left alone. Downgrade returns `read` only where the level is still `full`.

The personal rows of the holders of the upgraded set are rebuilt in the same migration (they are
what `/me`, ERP provisioning and casbin read), otherwise the screen would show a right that the
other systems do not have.

Revision ID: e7a3b9d14c26
Revises: c4e8a1d72f05
Create Date: 2026-12-09 10:00:00.000000+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e7a3b9d14c26"
down_revision: str | Sequence[str] | None = "c4e8a1d72f05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The set row alone is not enough: since DOST-2 (ADR-0033) the effective rights come from the
# employee's personal row, a copy of the sets with no live link. The holders of an upgraded set
# (`user_platform_roles_reserve`) get the same level on their personal row (maximum per section,
# so a holder who already has `full` from another set is unchanged). CRM casbin rules do not
# depend on the `eds.*` sections; ERP provisioning follows the catalog fingerprint change.
_UP = """
WITH upgraded AS (
    UPDATE platform_roles
    SET access = access || '{"eds.projects": "full"}'::jsonb,
        version = version + 1
    WHERE code = 'tpl:LAWYER' AND access->>'eds.projects' = 'read'
    RETURNING id
)
UPDATE platform_roles p
SET access = p.access || '{"eds.projects": "full"}'::jsonb,
    version = p.version + 1
FROM user_platform_roles_reserve h
JOIN upgraded u ON u.id = h.role_id
WHERE p.kind = 'personal' AND p.owner_user_id = h.user_id
  AND p.access->>'eds.projects' = 'read'
"""
# Downgrade is symmetric: the personal row falls back to `read` only for holders of a set that
# is still `full` and who do not get `full` from any other set they hold.
_DOWN = """
WITH downgraded AS (
    UPDATE platform_roles
    SET access = access || '{"eds.projects": "read"}'::jsonb,
        version = version + 1
    WHERE code = 'tpl:LAWYER' AND access->>'eds.projects' = 'full'
    RETURNING id
)
UPDATE platform_roles p
SET access = p.access || '{"eds.projects": "read"}'::jsonb,
    version = p.version + 1
FROM user_platform_roles_reserve h
JOIN downgraded d ON d.id = h.role_id
WHERE p.kind = 'personal' AND p.owner_user_id = h.user_id
  AND p.access->>'eds.projects' = 'full'
  AND NOT EXISTS (
      SELECT 1 FROM user_platform_roles_reserve h2
      JOIN platform_roles s ON s.id = h2.role_id
      WHERE h2.user_id = h.user_id AND s.id <> d.id AND s.access->>'eds.projects' = 'full'
  )
"""


def upgrade() -> None:
    op.execute(_UP)


def downgrade() -> None:
    op.execute(_DOWN)
