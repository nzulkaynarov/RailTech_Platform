#!/usr/bin/env bash
# Шлюз в режиме паспорта из compose не отказывает ни одному вызову продукта и отказывает вызову без паспорта (ADR-0035,
# AI-REJECT-1): настоящий LiteLLM той версии, что в Dockerfile шлюза, с обработчиком и конфигом репозитория, подставная
# модель (платных вызовов нет), общий клиент packages/rt-ai по каждой функции из схемы паспорта.
# RT_LITELLM_IMAGE=<образ> — взять собранный образ шлюза; RT_AI_PASSPORT_MODE=<режим> — другой режим (сравнение).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../../.." && pwd)"
gateway="$root/infra/ai/litellm"
version="$(sed -n 's/^ARG LITELLM_VERSION=//p' "$gateway/Dockerfile")"
[[ -n "$version" ]] || { echo "FAIL: в infra/ai/litellm/Dockerfile нет ARG LITELLM_VERSION"; exit 1; }
# shellcheck disable=SC2016  # the pattern is literal compose syntax
default="$(sed -n 's/.*RT_AI_PASSPORT_MODE: \${RT_AI_PASSPORT_MODE:-\([a-z]*\)}.*/\1/p' "$root/infra/compose/base.yml")"
[[ -n "$default" ]] || { echo "FAIL: в infra/compose/base.yml нет умолчания RT_AI_PASSPORT_MODE"; exit 1; }
run=(docker run --rm --memory 3g
  -v "$here/ai-passport-probe.py:/x/probe.py:ro" -v "$root/infra/ai/litellm.config.yaml:/x/config.yaml:ro"
  -v "$root/infra/ai/litellm.models.yaml:/x/models.yaml:ro"
  -v "$root/packages/contracts/ai/call-passport.schema.json:/x/call-passport.schema.json:ro"
  -v "$gateway/rt_ai_gateway:/x/gateway/rt_ai_gateway:ro" -v "$gateway/rt_ai:/x/gateway/rt_ai:ro" -e PYTHONPATH=/x/gateway
  -v "$root/packages/rt-ai/rt_ai:/x/client/rt_ai:ro" -e PYTHONDONTWRITEBYTECODE=1
  -e "RT_AI_PASSPORT_MODE=${RT_AI_PASSPORT_MODE:-$default}" -e RT_AI_STUB_MODE=on
  -e LITELLM_MASTER_KEY=sk-synthetic-master -e LITELLM_LOCAL_MODEL_COST_MAP=True)
if [[ -n "${RT_LITELLM_IMAGE:-}" ]]; then
  "${run[@]}" --network none --entrypoint python "$RT_LITELLM_IMAGE" /x/probe.py
else
  "${run[@]}" python:3.12-slim-bookworm sh -c \
    "pip install -q --root-user-action=ignore --disable-pip-version-check 'litellm[proxy]==$version' 'langfuse>=4.7,<5' >&2 && python /x/probe.py"
fi
echo "ai-passport-test: ok"
