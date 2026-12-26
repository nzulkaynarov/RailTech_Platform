#!/usr/bin/env bash
# Сторож маршрутов шлюза ИИ (ADR-0035, AI-REFUSE-1): таблица маршрутов прокси LiteLLM той версии, что в Dockerfile шлюза,
# совпадает со снимком ai-routes.snapshot.txt. Проверка паспорта и список закрытых маршрутов (rt_ai_gateway/routes.py)
# разобраны по этой таблице; после обновления LiteLLM она меняется, а список сам об этом не узнает.
#   bash ai-routes-test.sh           — сравнить
#   bash ai-routes-test.sh --write   — переписать снимок (только после прогона новых маршрутов; руками снимок не править)
# RT_LITELLM_IMAGE=<образ> — взять уже собранный образ шлюза вместо установки пакета в python:3.12.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../../.." && pwd)"
snapshot="$here/ai-routes.snapshot.txt"
fail() { echo "FAIL: $*"; exit 1; }

version="$(sed -n 's/^ARG LITELLM_VERSION=//p' "$root/infra/ai/litellm/Dockerfile")"
[[ -n "$version" ]] || fail "в infra/ai/litellm/Dockerfile нет ARG LITELLM_VERSION"
actual="$(mktemp)"; trap 'rm -f "$actual"' EXIT
run=(docker run --rm -v "$here/ai-routes-dump.py:/dump.py:ro" -e LITELLM_LOCAL_MODEL_COST_MAP=True)
if [[ -n "${RT_LITELLM_IMAGE:-}" ]]; then
  "${run[@]}" --network none --entrypoint python "$RT_LITELLM_IMAGE" /dump.py > "$actual"
else
  "${run[@]}" python:3.12-slim-bookworm sh -c \
    "pip install -q --root-user-action=ignore --disable-pip-version-check 'litellm[proxy]==$version' >&2 && python /dump.py" > "$actual"
fi
header="# LiteLLM $version; пишет infra/deploy/tests/ai-routes-test.sh --write"
if [[ "${1:-}" == --write ]]; then
  { echo "$header"; cat "$actual"; } > "$snapshot"
  echo "ai-routes: снимок переписан"
  exit 0
fi
if ! diff <(echo "$header"; cat "$actual") "$snapshot" > /dev/null; then
  diff "$snapshot" <(echo "$header"; cat "$actual") || true
  fail "таблица маршрутов LiteLLM $version разошлась со снимком («>» — появились, «<» — пропали): re-run the route sweep and classify the new routes — прогнать новые маршруты по настоящему прокси без паспорта, закрыть обходящие проверку в rt_ai_gateway/routes.py и переписать снимок: bash infra/deploy/tests/ai-routes-test.sh --write"
fi
echo "ai-routes-test: ok"
