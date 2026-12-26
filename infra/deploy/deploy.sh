#!/usr/bin/env bash
# Деплой на VPS 1 (запускается на сервере из каталога релиза; deploy.yml кладёт его туда и вызывает по SSH,
# вручную — так же: /opt/rt/releases/<тег>/infra/deploy/deploy.sh <тег>).
# Порядок: проверка env → pull образов → проверка базы CPU образов → проверка Caddyfile → pg_dump-гейт баз crm, erp и eds → миграции CRM, ERP и EDS →
# журналы уходящей версии в state/logs → up (Caddy - последним, DEPLOY-DOOR-1) → state → smoke. Всё это время замеряется, отвечают ли 80/443.
# Нет дампа — нет миграций: при сбое pg_dump скрипт останавливается до первой миграции, сервисы не трогаются.
# Откат кода — rollback.sh; откат данных — восстановление из дампа (docs/runbooks/deploy.md), автоматически не делается.
set -euo pipefail
# shellcheck source=infra/deploy/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

tag="${1:?usage: deploy.sh <тег-образов>}"
[[ "$tag" =~ ^[A-Za-z0-9_.-]+$ ]] || die "недопустимый тег: $tag"
rel="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
[[ "$(basename "$rel")" == "$tag" ]] || log "внимание: каталог релиза ($(basename "$rel")) не совпадает с тегом образов ($tag)"
release_readable "$rel" || die "не удалось открыть каталоги релиза $rel на чтение (нужны 755/644)"

# Автоматические секреты (REDIS_PROBE_PASSWORD, W15-H8b; ключ S3 offsite-backup S3_OFFSITE_*, OPS-GDRIVE) создаются здесь, до проверки CHANGE_ME: руками их на сервере не вписывают.
[[ ! -f "$RT_ENV_FILE" ]] || "$rel/infra/deploy/make-env-prod.sh" ensure-secrets "$RT_ENV_FILE"
require_env_file
# Домен Платформы (INF-P0-5): без него Caddy не получит сертификат, а compose упал бы на `:?` уже при разборе конфигурации.
require_env_var PLATFORM_DOMAIN "добавьте строку PLATFORM_DOMAIN=platform.railtech.uz (см. infra/.env.prod.example; A-запись домена на VPS 1 должна уже быть) и запустите деплой снова"
# Адрес поддержки (СЦ-3): клиенты видят его в письмах; заглушка example.com — не адрес. Основное место — Платформа.
warn_placeholder_email SUPPORT_EMAIL "задайте адрес поддержки в Платформе (Настройки · Компания · Налоги и валюты) или здесь"
# Схемы событий и подписки шины rt_bus вшиты в образ ERP (/opt/rt/contracts, B3, L14): файлов контрактов в релизе
# больше не требуется (общий файл схемы событий снят вместе с вебхуками ERP → CRM).
export RT_IMAGE_TAG="$tag"
# Дата выкладки — в «О системе» Платформы (W-REL); первая выкладка этого релиза, повтор её не меняет.
RT_RELEASE_DATE="$(release_date "$rel")"
export RT_RELEASE_DATE
# Каталог секретов владельца (ключ сервисного аккаунта Google для offsite-backup, OPS-GDRIVE): создаём сами, от deploy и chmod 700, —
# иначе Docker создал бы его при монтировании от root, и владелец не смог бы положить ключ без sudo. Пустой каталог — копия «не настроена».
export RT_SECRETS_DIR
install -d -m 700 "$RT_SECRETS_DIR" 2>/dev/null \
  || log "внимание: не удалось создать $RT_SECRETS_DIR (права на $RT_ROOT?): внешняя копия останется «не настроена», остальное не затронуто"
# Каталог файла-предупреждения (maintenance.json): создаём от deploy, иначе Docker создал бы его от root и скрипт не смог бы писать.
export RT_MAINTENANCE_DIR
install -d -m 755 "$RT_MAINTENANCE_DIR" 2>/dev/null \
  || log "внимание: не удалось создать $RT_MAINTENANCE_DIR (права на $RT_ROOT?): предупреждение о плановом обновлении не будет показано"
prev="$(state_get current_tag)"

log "тег $tag, релиз $rel, предыдущий: ${prev:-нет}"
compose "$rel" config -q

log "pull образов"
# Сбой сети к ghcr.io плавающий (TLS handshake timeout): до пяти попыток с паузами 5/10/20/40 с, затем прежнее поведение — ошибка (set -e).
retry "pull образов" compose "$rel" pull crm-api erp-backend cabinet-web litellm platform-bff platform-web eds-api offsite-backup

# Прод-CPU — база x86-64 v1 (servers.md): образ, которому нужен v2, ловим здесь, до дампа и миграций.
log "проверка базы CPU образов (cpu-baseline-check.sh)"
"$rel/infra/deploy/cpu-baseline-check.sh" "$rel" "$tag"

log "проверка Caddyfile релиза (до любых изменений)"
caddy_validate "$rel" || die "Caddyfile релиза $rel не проходит caddy validate: выкладка остановлена, сервисы не тронуты"

door_probe_start
trap door_probe_stop EXIT

log "pg_dump-гейт (crm, erp, eds)"
"$rel/infra/deploy/predeploy-dump.sh" "$tag"

log "миграции (после гейта)"
compose "$rel" run --rm --no-deps crm-migrate
compose "$rel" run --rm --no-deps erp-backend python manage.py migrate --noinput
# MAIL-SIG-1: проекция бланка в CRM заполняется событием ERP, а оно уходит только при правке карточки компании. Команда
# публикует бланк при каждой выкладке (идемпотентно: CRM применяет только более новый снимок); сбой не рвёт деплой.
compose "$rel" run --rm --no-deps erp-backend python manage.py publish_letterhead || log "ВНИМАНИЕ: бланк не опубликован — письма уйдут без названия компании, пока карточку не сохранят в ERP"
# EDS (волна 12): база `eds` и роль eds_app на VPS 2 создаются db-up.sh (docs/runbooks/deploy.md, «EDS на проде»); миграции — Alembic.
compose "$rel" run --rm --no-deps eds-migrate

save_outgoing_logs "$rel" "$prev"

# Политики доступа S3 применяются КАЖДЫЙ деплой, а не только при первой инициализации: хранилище на проде уже инициализировано, а
# CRM для «Состояния системы» читает бакет `wal` (W15-H8b) — без этого шага новая политика на живой RustFS не доехала бы.
# `run` без --no-deps сам поднимает rustfs и ждёт его здоровья; init.sh идемпотентен (политики и пользователи пересоздаются).
log "s3-init: бакеты, пользователи и политики доступа (идемпотентно)"
compose "$rel" run --rm s3-init

log "up (CRM, ERP, EDS, Cabinet; затем Платформа: её сбой не должен останавливать остальное — INF-P1-0; Caddy — последним)"
up_stack "$rel"

if [[ "$prev" != "$tag" ]]; then
  [[ -n "$prev" ]] && state_set previous_tag "$prev"
  state_set current_tag "$tag"
fi
ln -sfn "$rel" "$RT_ROOT/current"

log "smoke на сервере (по IP 127.0.0.1; сертификат при первом запуске может ещё выпускаться)"
"$rel/infra/deploy/smoke.sh" --domains "$(env_get CRM_DOMAIN)" "$(env_get ERP_DOMAIN)" "$(env_get CABINET_DOMAIN)" "$(env_get PLATFORM_DOMAIN)" \
  --resolve-ip 127.0.0.1 --insecure --retries 30 \
  || die "smoke не прошёл (четыре домена; при сбое только Платформы CRM, ERP и Cabinet уже работают): смотрите 'docker compose logs', откат кода — rollback.sh"

# RBAC CRM: /health не читает model.conf, поэтому права каталога casbin smoke не ловит; проверяем чтение из контейнера (DEPLOY-FETCH-PERMS).
crm_rbac_readable "$rel" \
  || die "crm-api не читает /app/casbin (model.conf, policy.seed.csv): права каталогов релиза $rel (нужны 755/644), откат кода — rollback.sh"

# EDS не имеет домена (внешнего маршрута нет), поэтому smoke его не видит: здоровье — по healthcheck контейнера.
for svc in eds-api eds-worker; do
  wait_healthy "$rel" "$svc" 120 || die "$svc не стал healthy за 120 с: 'docker compose logs eds-api eds-worker'; остальные сервисы уже работают, откат кода — rollback.sh"
done

cleanup_old "$tag" "$(state_get previous_tag)"
log "деплой $tag завершён"
