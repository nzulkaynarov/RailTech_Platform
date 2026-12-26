#!/usr/bin/env bash
# Журнал отказов шлюза ИИ на настоящем прокси (ADR-0035, AI-REFUSE-1): LiteLLM той версии, что в Dockerfile шлюза, с
# обработчиком и конфигом репозитория. Крупное тело (сотни сообщений, пачка эмбеддингов, инструменты) при отказе по
# паспорту и по ключу даёт свой статус, не 500, и запись доходит до журнала без телефона и почты: читает отказанный
# вызов после маски сам LiteLLM, и вызовом обработчика напрямую это не проверить.
# RT_LITELLM_IMAGE=<образ> — взять собранный образ шлюза; RT_GATEWAY_DIR=<папка> — другой обработчик (сравнение).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../../.." && pwd)"
gateway="${RT_GATEWAY_DIR:-$root/infra/ai/litellm}"
version="$(sed -n 's/^ARG LITELLM_VERSION=//p' "$root/infra/ai/litellm/Dockerfile")"
[[ -n "$version" ]] || { echo "FAIL: в infra/ai/litellm/Dockerfile нет ARG LITELLM_VERSION"; exit 1; }
run=(docker run --rm --memory 3g
  -v "$here/ai-refusal-probe.py:/x/probe.py:ro" -v "$root/infra/ai/litellm.config.yaml:/x/config.yaml:ro"
  -v "$gateway/rt_ai_gateway:/x/gateway/rt_ai_gateway:ro" -v "$gateway/rt_ai:/x/gateway/rt_ai:ro" -e PYTHONPATH=/x/gateway
  -e PYTHONDONTWRITEBYTECODE=1 -e RT_AI_PASSPORT_MODE=reject -e LITELLM_MASTER_KEY=sk-synthetic-master
  -e LANGFUSE_HOST=http://127.0.0.1:3999 -e LANGFUSE_PUBLIC_KEY=pk-synthetic -e LANGFUSE_SECRET_KEY=sk-synthetic
  -e LANGFUSE_FLUSH_INTERVAL=1 -e LITELLM_LOCAL_MODEL_COST_MAP=True)
if [[ -n "${RT_LITELLM_IMAGE:-}" ]]; then
  "${run[@]}" --network none --entrypoint python "$RT_LITELLM_IMAGE" /x/probe.py
else
  "${run[@]}" python:3.12-slim-bookworm sh -c \
    "pip install -q --root-user-action=ignore --disable-pip-version-check 'litellm[proxy]==$version' 'langfuse>=4.7,<5' >&2 && python /x/probe.py"
fi
echo "ai-refusal-test: ok"
