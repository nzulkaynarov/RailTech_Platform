"""Manager role: section "Projects" moves from read to full (CONTRACT-ROLE).

Owner decision 2026-12-08: the sales manager runs the project, so the `tpl:MANAGER` role gets
`eds.projects: full` ("Работать"). Only a role that still holds the old default (`read`) is
upgraded; a role where an administrator already chose another level (or removed the section)
is left alone. Downgrade returns `read` only where the level is still `full`.

Revision ID: c4e8a1d72f05
Revises: b1bc6ac5829c
Create Date: 2026-12-08 10:00:00.000000+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c4e8a1d72f05"
down_revision: str | Sequence[str] | None = "b1bc6ac5829c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UP = """
UPDATE platform_roles
SET access = access || '{"eds.projects": "full"}'::jsonb,
    version = version + 1
WHERE code = 'tpl:MANAGER' AND access->>'eds.projects' = 'read'
"""
_DOWN = """
UPDATE platform_roles
SET access = access || '{"eds.projects": "read"}'::jsonb,
    version = version + 1
WHERE code = 'tpl:MANAGER' AND access->>'eds.projects' = 'full'
"""


def upgrade() -> None:
    op.execute(_UP)


def downgrade() -> None:
    op.execute(_DOWN)
