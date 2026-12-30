#!/usr/bin/env bash
# Temporary pip-audit exceptions for the CRM backend (owner's decisions, docs/DECISIONS.md 2026-12-11, 2026-12-22 and 2026-12-30).
# Prints `--ignore-vuln <id>` for every advisory whose last valid day (UTC, YYYYMMDD) has not passed.
# After that day the advisory is reported again and the audit fails: extend only with a new owner's decision.
# An advisory is listed here only when no fixed release exists; remove the line as soon as one is published.
set -euo pipefail

today="${AUDIT_TODAY:-$(date -u +%Y%m%d)}"
[[ "$today" =~ ^[0-9]{8}$ ]] || { echo "audit_ignore: bad date '$today'" >&2; exit 2; }

# id                until     reason
exceptions='
PYSEC-2026-4403    20270131  orjson 3.13.0, no fixed release
PYSEC-2026-4404    20270131  orjson 3.13.0, no fixed release
PYSEC-2026-4405    20270131  orjson 3.13.0, no fixed release
PYSEC-2026-4406    20270131  orjson 3.13.0, no fixed release
CVE-2026-137940    20270131  pillow 13.0.0 (via docling-core), fix announced in 13.1.0, not on PyPI yet
'

while read -r id until _; do
  [ -n "$id" ] || continue
  [[ "$until" =~ ^[0-9]{8}$ ]] || { echo "audit_ignore: bad date for $id" >&2; exit 2; }
  if [ "$today" -le "$until" ]; then printf -- '--ignore-vuln %s\n' "$id"; fi
done <<< "$exceptions"
