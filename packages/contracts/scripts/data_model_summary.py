"""summary.json of the as-is data model register (MODEL-ASIS-1): exact counts per system, read from the three registers.

    uv run python scripts/data_model_summary.py [--check]

`--check` fails when summary.json differs from what the registers say (wired into `make -C packages/contracts check`).
Registers themselves are checked by `make -C apps/erp openapi-check` (job erp-schema), the CRM unit test
tests/test_data_model_register.py (job crm-unit) and `make check-eds`. One command regenerates everything:
`make -C packages/contracts data-model-as-is-tables`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from data_model_common import STALE_HINT, parse_counts

ROOT = Path(__file__).resolve().parents[3]
AS_IS = ROOT / "packages/contracts/data-model/as-is"
SYSTEMS = ("crm", "erp", "eds")


def build() -> str:
    systems = {name: parse_counts(AS_IS / f"{name}.tables.yaml") for name in SYSTEMS}
    total = {key: sum(c[key] for c in systems.values()) for key in systems["crm"]}
    return json.dumps({"schema_version": 1, "systems": systems, "total": total}, indent=2) + "\n"


def main() -> int:
    text, target = build(), AS_IS / "summary.json"
    if "--check" in sys.argv:
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            print(f"data model summary: {target} is stale: {STALE_HINT}")
            return 1
        print("data model summary: up to date")
        return 0
    target.write_text(text, encoding="utf-8")
    print(f"data model summary: wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
