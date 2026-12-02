"""As-is data model register of CRM (MODEL-ASIS-1): SQLAlchemy metadata -> docs/.../as-is/crm.yaml.

    cd apps/crm/backend && uv run python ../scripts/export_data_model.py [--check]

`--check` compares with the committed register byte for byte (wired into `make check-crm`).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "packages/contracts/scripts"), str(ROOT / "apps/crm/backend")]

from data_model_common import render, write_or_check  # noqa: E402
from data_model_sqlalchemy import tables_from_metadata  # noqa: E402

from app.models import Base  # noqa: E402

TARGET = ROOT / "docs/architecture/data-model/as-is/crm.yaml"


def main() -> int:
    tables = tables_from_metadata(Base.metadata, Base.registry)
    text = render("crm", "apps/crm/backend/app/models (SQLAlchemy metadata)", tables)
    return write_or_check(text, TARGET, "--check" in sys.argv, "crm data model")


if __name__ == "__main__":
    raise SystemExit(main())
