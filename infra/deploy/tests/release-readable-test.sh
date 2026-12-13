#!/usr/bin/env bash
# release_readable (lib.sh): a release fetched under umask 027 (dirs 750, files 640) becomes readable for another uid,
# executable bits stay as they were; deploy.sh calls it before `up`.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=infra/deploy/lib.sh
source "$here/../lib.sh"
w="$(mktemp -d)"; trap 'rm -rf "$w"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
(
  umask 027
  mkdir -p "$w/rel/apps/crm/infra/casbin" "$w/rel/infra/deploy"
  echo m > "$w/rel/apps/crm/infra/casbin/model.conf"
  printf '#!/bin/sh\n' > "$w/rel/infra/deploy/deploy.sh"; chmod 750 "$w/rel/infra/deploy/deploy.sh"
)
[[ "$(stat -c %a "$w/rel/apps/crm/infra/casbin")" == 750 ]] || fail "precondition: dir should be 750"
release_readable "$w/rel"
while IFS= read -r d; do [[ "$(stat -c %a "$d")" == 755 ]] || fail "dir $d is $(stat -c %a "$d")"; done < <(find "$w/rel" -type d)
[[ "$(stat -c %a "$w/rel/apps/crm/infra/casbin/model.conf")" == 644 ]] || fail "model.conf is $(stat -c %a "$w/rel/apps/crm/infra/casbin/model.conf")"
[[ -x "$w/rel/infra/deploy/deploy.sh" ]] || fail "deploy.sh lost its executable bit"
grep -q 'release_readable "\$rel"' "$here/../deploy.sh" || fail "deploy.sh does not call release_readable"
grep -q 'release_readable "\$rel"' "$here/../rollback.sh" || fail "rollback.sh does not call release_readable"
echo "release-readable: ok"
