#!/usr/bin/env bash
# Уборка за локальными тестовыми прогонами в Docker (инцидент 2026-12-02: 221 образ rt-platform-erp-backend:test-*, сотни
# служебных Postgres/Redis брошенных ERP_TEST_NS/ITEST_NS и тысяча их анонимных томов заполнили системный диск машины разработки).
# Подключается source из тестовых скриптов сразу после heavy-lock.sh:
#
#   . "$ROOT/../../scripts/docker-hygiene.sh"
#
# 1) Не чаще раза в RT_HYGIENE_EVERY секунд (3600) и только если ни один тестовый прогон сейчас не идёт: удаляет
#    неиспользуемые тестовые образы (метка rt.test.image=1) старше RT_HYGIENE_IMAGE_AGE (48h) и служебные контейнеры
#    прогонов (метка rt.test.service=1) старше RT_HYGIENE_CONTAINER_AGE часов (72) — вместе с их анонимными томами и сетями.
#    Удалённое пересоздаётся само при следующем прогоне своего NS: образ — из кэша сборки, база — миграциями.
# 2) Держит общий замок (flock -s) на всё время жизни скрипта: уборка берёт исключительный замок без ожидания, поэтому
#    образ или контейнер идущего прогона не удаляется между его шагами.
#
# Без уборки и без замка: CI=true, RT_HYGIENE=0, нет flock (macOS), каталог RT_HYGIENE_DIR недоступен на запись.
# Вложенные скрипты замок не берут повторно (RT_HYGIENE_HELD=1 уходит в окружение детей, FD наследуется).
# Кэш сборки BuildKit этот скрипт не трогает — его предел задаёт сборщик мусора демона (builder.gc в daemon.json).

_rt_hygiene_reap() {
  local image_age="${RT_HYGIENE_IMAGE_AGE:-48h}" container_hours="${RT_HYGIENE_CONTAINER_AGE:-72}" cutoff id created
  cutoff=$(($(date +%s) - container_hours * 3600))
  while read -r id created; do
    [[ -n "$id" ]] || continue
    created="$(date -d "$created" +%s 2>/dev/null)" || continue
    ((created < cutoff)) && docker rm -fv "$id" >/dev/null 2>&1 || true
  done < <(docker ps -a --filter label=rt.test.service=1 --format '{{.ID}} {{.CreatedAt}}' 2>/dev/null \
    | awk '{print $1, $2, $3, $4}')
  docker network prune -f --filter label=rt.test.service=1 --filter "until=${container_hours}h" >/dev/null 2>&1 || true
  docker image prune -a -f --filter label=rt.test.image=1 --filter "until=$image_age" >/dev/null 2>&1 || true
}

_rt_hygiene_acquire() {
  [[ "${RT_HYGIENE_HELD:-}" == 1 || "${CI:-}" == true || "${RT_HYGIENE:-}" == 0 ]] && return 0
  command -v flock >/dev/null 2>&1 || return 0
  local dir="${RT_HYGIENE_DIR:-/tmp/claude-$(id -u)/rt-hygiene}" now last
  if ! mkdir -p "$dir" 2>/dev/null || [[ ! -w "$dir" ]]; then
    echo "[hygiene] каталог $dir недоступен на запись — уборка не идёт" >&2
    return 0
  fi
  # 2>/dev/null — на составной команде: у голого exec он остался бы на stderr shell навсегда (как в heavy-lock.sh)
  { exec {RT_HYGIENE_FD}>"$dir/hygiene.lock"; } 2>/dev/null || return 0
  now="$(date +%s)"
  last="$(cat "$dir/last-reap" 2>/dev/null || echo 0)"
  [[ "$last" =~ ^[0-9]+$ ]] || last=0
  if ((now - last >= ${RT_HYGIENE_EVERY:-3600})) && flock -n -x "$RT_HYGIENE_FD"; then
    echo "$now" >"$dir/last-reap"
    _rt_hygiene_reap
  fi
  # Общий замок до выхода скрипта (из исключительного — понижение); ждёт, пока чужая уборка закончится.
  flock -s "$RT_HYGIENE_FD"
  export RT_HYGIENE_HELD=1
}

_rt_hygiene_acquire
