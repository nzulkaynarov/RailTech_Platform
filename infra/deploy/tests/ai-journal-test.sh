#!/usr/bin/env bash
# Тест выкладки журнала ИИ (ADR-0035, срез ИИ-1): шлюз без обработчика или без ключей журнала не проходит.
#  1. Конфиг шлюза: обработчик rt_ai_gateway, штатная запись langfuse (успех и сбой); образ копирует обработчик и ставит SDK.
#  2. Compose (dev и prod): у litellm ключи LANGFUSE_* и режим паспорта warn; прод — ключи те же, что у проекта Langfuse
#     (CRM_LANGFUSE_*), подставная модель выключена всегда; стенд — auto.
#  3. Прод без ключей журнала не собирается.
# Запуск: bash этот-файл (нужен docker compose, jq)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../../.." && pwd)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
fail() { echo "FAIL: $*"; exit 1; }
cfg="$root/infra/ai/litellm.config.yaml"; docker_file="$root/infra/ai/litellm/Dockerfile"
base="$root/infra/compose/base.yml"; prod="$root/infra/compose/prod.yml"; dev="$root/infra/compose/dev.yml"

# 1. Конфиг и образ.
grep -qE '^\s+callbacks: \["rt_ai_gateway\.handler\.proxy_handler_instance"\]' "$cfg" || fail "litellm.config.yaml: не подключён обработчик rt_ai_gateway"
grep -qE '^\s+success_callback: \["langfuse"\]' "$cfg" || fail "litellm.config.yaml: нет штатной записи журнала (success_callback langfuse)"
grep -qE '^\s+failure_callback: \["langfuse"\]' "$cfg" || fail "litellm.config.yaml: нет записи сбоев в журнал (failure_callback langfuse)"
[[ -f "$root/infra/ai/litellm/rt_ai_gateway/handler.py" ]] || fail "нет infra/ai/litellm/rt_ai_gateway/handler.py"
[[ -f "$root/infra/ai/litellm/rt_ai_gateway/call-passport.schema.json" ]] || fail "в образе шлюза нет схемы паспорта"
grep -q '^COPY rt_ai_gateway ' "$docker_file" && grep -q '^COPY rt_ai ' "$docker_file" || fail "Dockerfile litellm: обработчик не копируется в образ"
grep -q '"langfuse>=4.7,<5"' "$docker_file" || fail "Dockerfile litellm: не ставится SDK langfuse для штатной записи"
grep -q 'ENV PYTHONPATH=/app' "$docker_file" || fail "Dockerfile litellm: /app не в PYTHONPATH — обработчик не импортируется"

# 2. Compose.
mkenv() { sed 's/CHANGE_ME/ci-only-value/' "$1" > "$2"; }
mkenv "$root/infra/.env.prod.example" "$tmp/env.prod"
grep -v '^#' "$root/.env.example" | grep -v '^$' > "$tmp/env.dev.raw"; mkenv "$tmp/env.dev.raw" "$tmp/env.dev"
export RT_IMAGE_TAG=ai-journal-test
docker compose -f "$base" -f "$prod" --env-file "$tmp/env.prod" --profile observability --profile kb-ingest --profile mcp config --format json > "$tmp/prod.json"
docker compose -f "$base" -f "$dev" --env-file "$tmp/env.dev" --profile observability config --format json > "$tmp/dev.json"
for f in dev prod; do
  jq -e '.services.litellm.environment | .LANGFUSE_HOST == "http://langfuse-web:3000" and .RT_AI_PASSPORT_MODE == "reject"' "$tmp/$f.json" >/dev/null \
    || fail "$f: у litellm нет LANGFUSE_HOST или режима паспорта reject"
  jq -e '.services.litellm.environment.LITELLM_WORKER_STARTUP_HOOKS == "rt_ai_gateway.routes:close_routes_around_the_passport"' "$tmp/$f.json" >/dev/null \
    || fail "$f: шлюз запускается без закрытия маршрутов мимо паспорта"
  jq -e '.services.litellm.volumes | map(.target) | index("/app/config.yaml") != null' "$tmp/$f.json" >/dev/null || fail "$f: litellm без config.yaml"
done
pk="$(grep '^CRM_LANGFUSE_PUBLIC_KEY=' "$tmp/env.prod" | cut -d= -f2-)"; sk="$(grep '^CRM_LANGFUSE_SECRET_KEY=' "$tmp/env.prod" | cut -d= -f2-)"
[[ -n "$pk" && -n "$sk" ]] || fail "infra/.env.prod.example: нет CRM_LANGFUSE_PUBLIC_KEY/SECRET_KEY"
jq -e --arg pk "$pk" --arg sk "$sk" '.services.litellm.environment | .LANGFUSE_PUBLIC_KEY == $pk and .LANGFUSE_SECRET_KEY == $sk' "$tmp/prod.json" >/dev/null \
  || fail "prod: у litellm нет ключей журнала ИИ (CRM_LANGFUSE_*)"
jq -e '.services.litellm.environment.RT_AI_STUB_MODE == "off"' "$tmp/prod.json" >/dev/null || fail "prod: подставная модель шлюза не выключена"
jq -e '.services.litellm.environment.RT_AI_STUB_MODE == "auto"' "$tmp/dev.json" >/dev/null || fail "dev: подставная модель стенда не в режиме auto"
# Даже если кто-то задал режим в .env прода, прод его не принимает.
echo 'RT_AI_STUB_MODE=on' >> "$tmp/env.prod"
docker compose -f "$base" -f "$prod" --env-file "$tmp/env.prod" --profile observability --profile kb-ingest --profile mcp config --format json \
  | jq -e '.services.litellm.environment.RT_AI_STUB_MODE == "off"' >/dev/null || fail "prod: RT_AI_STUB_MODE из .env включил подставную модель"

# 3. Прод без ключей журнала не собирается.
grep -vE '^CRM_LANGFUSE_(PUBLIC|SECRET)_KEY=' "$tmp/env.prod" > "$tmp/env.nokeys"
if docker compose -f "$base" -f "$prod" --env-file "$tmp/env.nokeys" --profile observability --profile kb-ingest --profile mcp config -q >/dev/null 2>&1; then
  fail "prod собирается без ключей журнала ИИ (CRM_LANGFUSE_*)"
fi
echo "ai-journal-test: ok"
