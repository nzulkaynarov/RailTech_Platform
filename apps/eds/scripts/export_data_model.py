"""As-is data model register of EDS (MODEL-ASIS-1): SQLAlchemy metadata -> eds.tables.yaml.

    cd apps/eds && uv run python scripts/export_data_model.py [--check]

`--check` compares with the committed register byte for byte (wired into `make check-eds`).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "packages/contracts/scripts"), str(ROOT / "apps/eds")]

TARGET = ROOT / "packages/contracts/data-model/as-is/eds.tables.yaml"


def _models():
    """Metadata and registry of the app models (import inside: it needs the sys.path set above)."""
    from app.models import Base

    return Base.metadata, Base.registry


def main() -> int:
    # Imports follow the sys.path setup above: inside the function, so that E402 does not apply.
    from data_model_common import render, write_or_check
    from data_model_sqlalchemy import tables_from_metadata

    tables = tables_from_metadata(*_models())
    text = render("eds", "apps/eds/app/models (SQLAlchemy metadata)", tables)
    return write_or_check(text, TARGET, "--check" in sys.argv, "eds data model")


if __name__ == "__main__":
    raise SystemExit(main())
