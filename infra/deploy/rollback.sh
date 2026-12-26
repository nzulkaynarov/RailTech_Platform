#!/usr/bin/env bash
# Откат кода на VPS 1 к предыдущему тегу (или к указанному): образы и конфигурация compose того релиза.
# Миграции БД НЕ откатываются и дамп не восстанавливается — это отдельное решение (docs/runbooks/deploy.md,
# «Восстановление из бэкапа»); откат кода безопасен, пока миграции предыдущего релиза обратно совместимы.
#   rollback.sh [тег]
set -euo pipefail
# shellcheck source=infra/deploy/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

cur="$(state_get current_tag)"
target="${1:-$(state_get previous_tag)}"
[[ -n "$target" ]] || die "нет предыдущего тега для отката (state/previous_tag пуст) — укажите тег: rollback.sh <тег>"
[[ "$target" =~ ^[A-Za-z0-9_.-]+$ ]] || die "недопустимый тег: $target"
[[ "$target" != "$cur" ]] || die "тег $target уже текущий"
rel="$(release_dir "$target")"
[[ -d "$rel/infra/compose" ]] || die "каталог релиза $rel не найден (хранятся последние пять релизов)"
release_readable "$rel" || die "не удалось открыть каталоги релиза $rel на чтение (нужны 755/644)"

require_env_file
export RT_IMAGE_TAG="$target"
# Версия «О системе» после отката — дата выкладки того релиза (W-REL).
RT_RELEASE_DATE="$(release_date "$rel")"
export RT_RELEASE_DATE
log "откат $cur → $target"
compose "$rel" config -q
# Платформа (INF-P0-5) есть не в каждом релизе: откат на тег до неё не должен просить у compose несуществующие сервисы.
pull_services=(crm-api erp-backend cabinet-web)
smoke_domains=("$(env_get CRM_DOMAIN)" "$(env_get ERP_DOMAIN)" "$(env_get CABINET_DOMAIN)")
services="$(compose "$rel" config --services)"
# Старые SPA CRM и ERP (crm-web, erp-web) удалены 2026-11-11: есть только в релизах до сноса.
for svc in crm-web erp-web; do
  if grep -qx "$svc" <<<"$services"; then pull_services+=("$svc"); fi
done
if grep -qx platform-bff <<<"$services"; then
  pull_services+=(platform-bff platform-web)
  smoke_domains+=("$(env_get PLATFORM_DOMAIN)")
fi
# EDS (волна 12) тоже есть не в каждом релизе; домена у него нет (маршрута наружу нет), здоровье — по healthcheck контейнера.
have_eds=0
if grep -qx eds-api <<<"$services"; then pull_services+=(eds-api); have_eds=1; fi
retry "pull образов" compose "$rel" pull "${pull_services[@]}" || log "pull не удался — используются локальные образы"
# На откате проверка не блокирует: этот релиз уже работал; непринятый файл всё равно отклонит reload.
caddy_validate "$rel" || log "ВНИМАНИЕ: Caddyfile релиза $rel не проверен (причина выше): откат продолжается"
door_probe_start
trap door_probe_stop EXIT
save_outgoing_logs "$rel" "$cur"
up_stack "$rel"

state_set previous_tag "$cur"
# Откаченный релиз не должен вернуться сам (дневной тик ВЫКЛ-2, ночная выкладка): помечаем его в failed_tags; ручной deploy берёт.
mark_failed_tag "$cur"
state_set current_tag "$target"
ln -sfn "$rel" "$RT_ROOT/current"

"$rel/infra/deploy/smoke.sh" --domains "${smoke_domains[@]}" \
  --resolve-ip 127.0.0.1 --insecure --retries 30 \
  || die "smoke после отката не прошёл — смотрите docker compose logs"
if [[ $have_eds -eq 1 ]]; then
  for svc in eds-api eds-worker; do
    wait_healthy "$rel" "$svc" 120 || die "после отката $svc не стал healthy — смотрите docker compose logs eds-api eds-worker"
  done
fi
log "откат на $target завершён (миграции БД не откатывались)"
