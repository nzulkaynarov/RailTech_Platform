#!/usr/bin/env bash
# Общие функции скриптов деплоя (source, не запускать). Раскладка на VPS 1 (docs/runbooks/deploy.md):
#   /opt/rt/.env.prod            переменные прода (chmod 600), только на сервере
#   /opt/rt/releases/<тег>/      infra/ и apps/crm/infra/casbin выбранной версии (кладёт deploy.yml)
#   /opt/rt/state/               current_tag, previous_tag, predeploy/ (дампы перед миграциями)
#   /opt/rt/maintenance/         maintenance.json - предупреждение о плановом обновлении (scripts/maintenance-notice.sh), Caddy читает
#   /opt/rt/ops/                 файлы, смонтированные в долгие сервисы: offsite-sync.<sha>.sh (BEK-1), caddy/Caddyfile (DEPLOY-DOOR-1)
#   /opt/rt/state/logs/          журналы уходящих версий (DEPLOY-DOOR-1)
#   /opt/rt/secrets/             секреты владельца вне .env.prod (gdrive-sa.json — ключ внешней копии), chmod 700
# shellcheck shell=bash

RT_ROOT="${RT_ROOT:-/opt/rt}"
RT_ENV_FILE="${RT_ENV_FILE:-$RT_ROOT/.env.prod}"
RT_RELEASES="${RT_RELEASES:-$RT_ROOT/releases}"
RT_STATE="${RT_STATE:-$RT_ROOT/state}"
# Секреты, которые владелец кладёт на сервер сам (ключ сервисного аккаунта Google для offsite-backup, OPS-GDRIVE): chmod 700, владелец deploy.
RT_SECRETS_DIR="${RT_SECRETS_DIR:-$RT_ROOT/secrets}"
RT_MAINTENANCE_DIR="${RT_MAINTENANCE_DIR:-$RT_ROOT/maintenance}"

log() { printf '▸ %s\n' "$*"; }
die() { printf '✘ %s\n' "$*" >&2; exit 1; }

# Повтор сетевой команды при плавающих сбоях (ghcr.io: «TLS handshake timeout» при docker login / compose pull).
# retry <метка> <команда...>: до RT_RETRY_MAX (5) попыток с паузами RT_RETRY_DELAY (5) с, затем вдвое больше: 5, 10, 20, 40 с.
# Повтор — при любом коде выхода ≠ 0; после последней неудачной попытки возвращается её код (вызывающий решает, что дальше —
# прежнее поведение). В журнал — метка, номер попытки и код; аргументы команды не печатаются (в них могут быть секреты).
# stdin команде не пробрасывается повторно: для login передавайте источник внутри самой команды (функция с printf | ssh).
retry() {
  local label="$1"; shift
  local max="${RT_RETRY_MAX:-5}" delay="${RT_RETRY_DELAY:-5}" n=1 rc=0
  while true; do
    if "$@"; then
      (( n == 1 )) || log "$label: удалось с попытки $n из $max"
      return 0
    else
      rc=$?
    fi
    if (( n >= max )); then
      log "$label: попытка $n из $max не удалась (код $rc), повторов больше нет" >&2
      return "$rc"
    fi
    log "$label: попытка $n из $max не удалась (код $rc), повтор через $delay с" >&2
    sleep "$delay"
    delay=$((delay * 2)); n=$((n + 1))
  done
}

# Значение переменной из env-файла (без source: в значениях могут быть спецсимволы).
env_get() { grep -E "^$1=" "$RT_ENV_FILE" | tail -1 | cut -d= -f2-; }

require_env_file() {
  [[ -f "$RT_ENV_FILE" ]] || die "нет $RT_ENV_FILE — создайте: infra/deploy/make-env-prod.sh init"
  local mode
  mode="$(stat -c '%a' "$RT_ENV_FILE" 2>/dev/null || stat -f '%Lp' "$RT_ENV_FILE")"
  [[ "$mode" == 600 ]] || die "$RT_ENV_FILE должен быть chmod 600 (сейчас $mode)"
  if grep -qE '^[A-Z0-9_]+=.*(CHANGE_ME|192\.0\.2\.)' "$RT_ENV_FILE"; then
    grep -nE '^[A-Z0-9_]+=.*(CHANGE_ME|192\.0\.2\.)' "$RT_ENV_FILE" | cut -d= -f1 | sed 's/^/    не заполнено: /' >&2
    die "в $RT_ENV_FILE остались CHANGE_ME или адреса-заглушки 192.0.2.x"
  fi
}

# Обязательная переменная env-файла: непустое значение, иначе понятная ошибка (а не «set in .env» из compose посреди pull).
# require_env_var <ИМЯ> <подсказка-как-добавить>
require_env_var() {
  local name="$1" hint="$2" value
  value="$(env_get "$name" || true)"
  [[ -n "$value" ]] || die "в $RT_ENV_FILE нет $name (или значение пусто): $hint"
}

# Адрес-заглушка (…@example.com/.org) или пусто — предупреждение в журнале выкладки (СЦ-3). Не остановка: настоящий
# адрес поддержки задаётся в Платформе (Настройки · Компания · Налоги и валюты), переменная — только запасной.
# warn_placeholder_email <ИМЯ> <подсказка>
warn_placeholder_email() {
  local name="$1" hint="$2" v
  v="$(env_get "$name" || true)"
  v="${v//$'\r'/}"
  v="${v//[[:space:]]/}"
  if [[ -z "$v" ]] || grep -qiE '@example\.(com|org)$' <<<"$v"; then
    log "внимание: в $RT_ENV_FILE $name пуст или заглушка: $hint"
  fi
  return 0
}

# Служебные файлы долгих сервисов (BEK-1): путь монтирования обязан меняться только при смене СОДЕРЖИМОГО. Файлы из каталога релиза
# (`../offsite/offsite-sync.sh`) меняют путь на каждой выкладке, и compose пересоздавал бы контейнер, убивая идущую копию.
# stable_ops_file <файл-в-релизе> — кладёт копию в $RT_OPS_DIR/<имя>.<sha256:12>.<расширение> (если её ещё нет) и печатает этот путь;
# при сбое установки печатает исходный путь (сервис тогда пересоздаётся, как раньше). Хранятся пять последних копий каждого файла.
RT_OPS_DIR="${RT_OPS_DIR:-$RT_ROOT/ops}"
stable_ops_file() {
  local src="$1" name stem ext dst old
  name="$(basename "$src")"; stem="${name%.*}"; ext="${name##*.}"
  dst="$RT_OPS_DIR/$stem.$(sha256sum "$src" | cut -c1-12).$ext"
  if [[ ! -f "$dst" ]]; then
    if ! { install -d -m 755 "$RT_OPS_DIR" && install -m 644 "$src" "$dst.new.$$" && mv -f "$dst.new.$$" "$dst"; } 2>/dev/null; then
      rm -f "$dst.new.$$" 2>/dev/null || true
      echo "внимание: не удалось установить $name в $RT_OPS_DIR: сервис будет пересоздан при выкладке" >&2
      echo "$src"; return 0
    fi
  fi
  # Файл, смонтированный в работающий (или остановленный) контейнер, не удаляем: иначе его перезапуск упал бы на монтировании.
  local used
  local ids
  ids="$(docker ps -aq --filter label=com.docker.compose.service=offsite-backup 2>/dev/null || true)"
  used=""
  # shellcheck disable=SC2086  # список ID без пробелов внутри
  [[ -z "$ids" ]] || used="$(docker inspect -f '{{range .Mounts}}{{println .Source}}{{end}}' $ids 2>/dev/null || true)"
  # shellcheck disable=SC2012  # имена — наши, без пробелов; нужна сортировка по времени
  for old in $(ls -1t "$RT_OPS_DIR/$stem."*".$ext" 2>/dev/null | tail -n +6); do
    [[ "$old" == "$dst" ]] || grep -qxF "$old" <<<"$used" || rm -f "$old" 2>/dev/null || true
  done
  echo "$dst"
}

# compose <каталог-релиза> <аргументы...>; тег образов — из окружения (RT_IMAGE_TAG), профили — из RT_PROFILES.
compose() {
  local rel="$1"; shift
  local profiles=() p
  IFS=',' read -ra ps <<<"$(env_get RT_PROFILES)"
  for p in "${ps[@]:-}"; do [[ -n "$p" ]] && profiles+=(--profile "$p"); done
  # offsite-backup (долгая копия, BEK-1): скрипт монтируется по пути, зависящему от содержимого, а не от каталога релиза.
  local OFFSITE_SCRIPT_PATH
  OFFSITE_SCRIPT_PATH="$(stable_ops_file "$rel/infra/offsite/offsite-sync.sh")"
  export OFFSITE_SCRIPT_PATH
  # Caddyfile - из постоянного каталога (см. caddy_apply).
  export CADDY_CONFIG_DIR
  CADDY_CONFIG_DIR="$(caddy_dir)"
  # RT_COMPOSE_TIMEOUT=<с> перед вызовом - предел времени (reload, проверка Caddyfile).
  local bound=()
  [[ -z "${RT_COMPOSE_TIMEOUT:-}" ]] || bound=(timeout -k 10 "$RT_COMPOSE_TIMEOUT")
  ${bound[@]+"${bound[@]}"} docker compose -f "$rel/infra/compose/base.yml" -f "$rel/infra/compose/prod.yml" \
    --env-file "$RT_ENV_FILE" ${profiles[@]+"${profiles[@]}"} "$@"
}

# ---------- вход на 80/443: Caddy (DEPLOY-DOOR-1) ----------
# Caddyfile монтируется не из каталога релиза, а из постоянного $RT_OPS_DIR/caddy (каталог, чтобы контейнер видел замену файла): путь не
# меняется от выкладки к выкладке, и compose не пересоздаёт Caddy. Сменился только Caddyfile - проверка и graceful reload без перезапуска.
# Сменились определение или образ - пересоздание последним шагом, когда апстримы уже healthy.
RT_UPSTREAM_WAIT="${RT_UPSTREAM_WAIT:-360}"   # с запасом к healthcheck erp-backend (start_period 40 с + 20 × 15 с)

caddy_dir() { echo "$RT_OPS_DIR/caddy"; }

# Релиз с постоянным путём Caddyfile; релизы до DEPLOY-DOOR-1 (откат на них) монтируют файл из своего каталога.
caddy_stable() { grep -q 'CADDY_CONFIG_DIR' "$1/infra/compose/prod.yml" 2>/dev/null; }

RT_RELOAD_TIMEOUT="${RT_RELOAD_TIMEOUT:-60}"   # зависший Caddy не должен держать замок выкладки

# Постоянный каталог Caddyfile есть и открыт на запись. Иначе - причина словами: чаще всего его создал root (docker при монтировании).
caddy_dir_ready() {
  local dir; dir="$(caddy_dir)"
  install -d -m 755 "$dir" 2>/dev/null && [[ -w "$dir" ]] && return 0
  echo "каталог $dir недоступен для записи пользователю $(id -un) (владелец $(stat -c %U "$dir" 2>/dev/null || stat -c %U "$RT_OPS_DIR" 2>/dev/null || echo '?')): проверьте владельца $RT_OPS_DIR" >&2
  return 1
}

# Проверка Caddyfile релиза образом и окружением этого релиза - до любых изменений на сервере. Каталог создаётся заранее: иначе
# Docker создал бы его при монтировании от root, и скрипт не смог бы положить в него файл.
caddy_validate() {
  local rel="$1"
  caddy_stable "$rel" || return 0
  caddy_dir_ready || return 1
  RT_COMPOSE_TIMEOUT=300 compose "$rel" run --rm --no-deps -v "$rel/infra/caddy/Caddyfile.prod:/tmp/Caddyfile.next:ro" caddy \
    caddy validate --config /tmp/Caddyfile.next --adapter caddyfile
}

# Последний шаг подъёма стека: положить Caddyfile, дать compose пересоздать Caddy, только если сменилось его определение, иначе reload,
# если файл отличается от последнего применённого (.applied: выкладка, убитая между записью файла и reload, доделается следующей).
caddy_apply() {
  local rel="$1" dir src sum before after
  if ! caddy_stable "$rel"; then compose "$rel" up -d --no-deps caddy; return; fi
  dir="$(caddy_dir)"; src="$rel/infra/caddy/Caddyfile.prod"
  caddy_dir_ready || return 1
  sum="$(sha256sum "$src" | cut -d' ' -f1)"
  # .prev - прежний ДРУГОЙ файл: повтор после сбоя не должен затереть его новым.
  if [[ -f "$dir/Caddyfile" ]] && ! cmp -s "$dir/Caddyfile" "$src"; then cp -f "$dir/Caddyfile" "$dir/Caddyfile.prev" || return 1; fi
  install -m 644 "$src" "$dir/.Caddyfile.new" && mv -f "$dir/.Caddyfile.new" "$dir/Caddyfile" || return 1
  before="$(compose "$rel" ps -q caddy 2>/dev/null || true)"
  compose "$rel" up -d --no-deps caddy || return 1
  after="$(compose "$rel" ps -q caddy 2>/dev/null || true)"
  if [[ -n "$before" && "$before" == "$after" && "$sum" != "$(cat "$dir/.applied" 2>/dev/null || true)" ]]; then
    log "Caddyfile изменился: reload без перезапуска"
    if ! RT_COMPOSE_TIMEOUT="$RT_RELOAD_TIMEOUT" compose "$rel" exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile; then
      # Caddy остался на прежней конфигурации; возвращаем и файл, чтобы перезапуск контейнера не взял непринятый.
      [[ ! -f "$dir/Caddyfile.prev" ]] || mv -f "$dir/Caddyfile.prev" "$dir/Caddyfile"
      rm -f "$dir/.applied"   # что сейчас в памяти Caddy, неизвестно: следующая выкладка сделает reload заново
      echo "caddy reload не принял новый Caddyfile (или не ответил за $RT_RELOAD_TIMEOUT с): оставлен прежний" >&2
      return 1
    fi
  fi
  printf '%s\n' "$sum" > "$dir/.applied"
}

# Поднимает стек релиза так, чтобы сбой Платформы (INF-P1-0) не ронял остальное и чтобы вход не закрывался (DEPLOY-DOOR-1):
# 1) всё, кроме Caddy и Платформы (прежний Caddy всё это время отвечает на 80/443); 2) Платформа отдельно, её сбой - предупреждение,
# а не отказ деплоя/отката (итог по Платформе даёт smoke, четвёртый домен); 3) ждём апстримы Caddy (crm-api, erp-backend, cabinet-web);
# не дождались - отказ, прежний Caddy не тронут; 4) Caddy - последним. Релиз до Платформы (откат на старый тег) - без шага 2.
up_stack() {
  local rel="$1" services svc others=() platform=0
  services="$(compose "$rel" config --services)"
  for svc in $services; do
    case "$svc" in
      caddy) ;;
      platform-bff | platform-web) platform=1 ;;
      *) others+=("$svc") ;;
    esac
  done
  compose "$rel" up -d --remove-orphans "${others[@]}"
  if [[ $platform == 1 ]]; then
    compose "$rel" up -d --no-deps platform-bff platform-web \
      || log "внимание: Платформа не поднялась (docker compose logs platform-bff); CRM, ERP и Cabinet подняты, её домен отдаёт 502"
  fi
  for svc in crm-api erp-backend cabinet-web; do
    wait_healthy "$rel" "$svc" "$RT_UPSTREAM_WAIT" \
      || die "$svc не стал healthy за $RT_UPSTREAM_WAIT с: Caddy не тронут ('docker compose logs $svc')"
  done
  caddy_apply "$rel" || die "Caddy не применил конфигурацию релиза: 'docker compose logs caddy'"
}

# ---------- сколько вход не отвечал (DEPLOY-DOOR-1) ----------
# Раз в секунду спрашиваем 80 и 443 на 127.0.0.1; любой HTTP-ответ - «открыто» (путь /__door отвечает сам Caddy, бэкенды не трогаются).
# Время без ответа пишется в state/door_closed_s: его берёт auto-deploy.sh в строку журнала. Замер ничего не роняет и не откатывает.
RT_DOOR_WARN_S="${RT_DOOR_WARN_S:-15}"   # штатно 0; пересоздание Caddy - это до 10 с остановки (долгие соединения) и старт
RT_DOOR_INTERVAL="${RT_DOOR_INTERVAL:-1}"

door_open() { # <домен CRM>
  curl -s -o /dev/null --max-time 2 "http://127.0.0.1/__door" || return 1
  [[ -z "$1" ]] || curl -s -k -o /dev/null --max-time 2 --resolve "$1:443:127.0.0.1" "https://$1/__door"
}

door_probe_loop() { # <pid выкладки> <домен CRM>
  local parent="$1" domain="$2" closed=0 since="" now total
  set +e
  while kill -0 "$parent" 2>/dev/null; do
    now="$(date +%s%3N)"
    if door_open "$domain"; then
      [[ -z "$since" ]] || closed=$((closed + now - since))
      since=""; total=$closed
    else
      [[ -n "$since" ]] || since="$now"
      total=$((closed + $(date +%s%3N) - since))
    fi
    echo "$(((total + 999) / 1000))" > "$RT_STATE/.door_closed_s.new" && mv -f "$RT_STATE/.door_closed_s.new" "$RT_STATE/door_closed_s"
    sleep "$RT_DOOR_INTERVAL"
  done
}

door_probe_start() {
  DOOR_PID=""
  mkdir -p "$RT_STATE" && rm -f "$RT_STATE/door_closed_s" || return 0
  # вывод - в никуда, замок выкладки (fd 9 тика) не наследуется
  door_probe_loop "$$" "$(env_get CRM_DOMAIN || true)" >/dev/null 2>&1 9>&- &
  DOOR_PID=$!
}

door_probe_stop() {
  local s
  [[ -n "${DOOR_PID:-}" ]] || return 0
  sleep "$RT_DOOR_INTERVAL"   # последний замер после smoke
  kill "$DOOR_PID" 2>/dev/null || true
  wait "$DOOR_PID" 2>/dev/null || true
  DOOR_PID=""
  s="$(cat "$RT_STATE/door_closed_s" 2>/dev/null || true)"
  [[ -n "$s" ]] || return 0
  log "вход на 80/443 не отвечал: $s с"
  [[ "$s" -le "$RT_DOOR_WARN_S" ]] || log "ВНИМАНИЕ: вход на 80/443 не отвечал $s с (порог $RT_DOOR_WARN_S с) - смотрите журнал выкладки и 'docker compose logs caddy'"
  return 0
}

# ---------- журналы уходящей версии (DEPLOY-DOOR-1) ----------
# Журнал json-file умирает вместе с контейнером: перед пересозданием пишем его в state/logs/<время>-<тег>/<сервис>.log.gz.
# Caddy - всё (он мал и без токенов: фильтр Caddyfile), остальные - ошибки и предупреждения со следом стека. Только `docker logs`:
# окружение контейнеров не читается. Langfuse и ClickHouse не сохраняются (в их журналы могут попадать тексты запросов к моделям).
# Токены, пароли, e-mail и телефоны маскируются; имена людей в тексте ошибок остаться могут - права как у state/.
RT_LOG_KEEP="${RT_LOG_KEEP:-10}"        # сохранений
RT_LOG_MAX_MB="${RT_LOG_MAX_MB:-200}"   # и не больше стольких МБ на все
RT_LOG_SKIP="langfuse-web langfuse-worker clickhouse"

# Один проход sed. В правилах: q - кавычка любого вида, v - значение (в кавычках целиком или до разделителя).
mask_log() {
  local q="[\"']" v="(\"[^\"]*\"|'[^']*'|[^ ;&\"',}]+)"
  sed -E \
    -e 's#bot[0-9]{6,}:[A-Za-z0-9_-]{20,}#bot***#g' \
    -e 's#[0-9]{8,10}:[A-Za-z0-9_-]{35}#***#g' \
    -e 's#eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*#***#g' \
    -e 's#(Bearer) +[A-Za-z0-9._~+/=-]{8,}#\1 ***#gI' \
    -e 's#(Basic|Token) +[A-Za-z0-9._~+/=-]{8,}#\1 ***#g' \
    -e 's#sk-[A-Za-z0-9_-]{8,}#sk-***#g' \
    -e 's#(://)[^/@ "]*:[^/@ "]+@#\1***@#g' \
    -e "s#((set-)?cookie$q?\]? *[:=,]).*#\1 ***#I" \
    -e "s#(x-api-key$q?\]? *[:=,] *\[?b?$q?)[^ \"',}]+#\1***#gI" \
    -e "s#((password|passwd|secret|token|api[-_]?key|access_?key|signature|sessionid|_key)$q?[=:] *)$v#\1***#gI" \
    -e 's#((/|%2F)(auth(/|%2F)magic|d)(/|%2F))[^/?\# "'\''&]+#\1***#g' \
    -e 's#[A-Za-z0-9._%+-]+(@|%40)[A-Za-z0-9.-]+\.[A-Za-z]{2,}#***@***#g' \
    -e 's#(\+|%2B)[0-9]([ ()-]{0,2}[0-9]){8,14}#+***#g' \
    -e 's#\b998([ ()-]{0,2}[0-9]){9}\b#998***#g' \
    -e 's#\b[0-9]{14}\b#***#g'
}

# save_outgoing_logs <каталог-релиза> <уходящий тег>: сбой сохранения не останавливает выкладку.
save_outgoing_logs() {
  local rel="$1" tag="${2:-none}" root dir list svc id
  root="$RT_STATE/logs"
  dir="$root/$(date -u +%Y%m%dT%H%M%SZ)-${tag:0:12}"
  list="$(compose "$rel" ps -a --format '{{.Service}} {{.ID}}' 2>/dev/null)" || { log "внимание: журналы уходящей версии не сохранены (compose ps)"; return 0; }
  [[ -n "$list" ]] || return 0
  install -d -m 750 "$root" "$dir" 2>/dev/null || { log "внимание: журналы уходящей версии не сохранены (нет каталога $dir)"; return 0; }
  while read -r svc id; do
    [[ "$svc" =~ ^[A-Za-z0-9_-]+$ && -n "$id" && " $RT_LOG_SKIP " != *" $svc "* ]] || continue
    {
      if [[ "$svc" == caddy ]]; then
        timeout 60 docker logs --timestamps "$id" 2>&1
      else
        timeout 60 docker logs --timestamps "$id" 2>&1 | grep -a -iE -A20 'error|warn|exception|traceback|critical|fatal|panic'
      fi
    } | tail -c 5242880 | mask_log | gzip > "$dir/$svc.log.gz" || true
  done <<<"$list"
  log "журналы уходящей версии: $dir"
  prune_saved_logs "$root"
  return 0
}

prune_saved_logs() { # <каталог>: имена начинаются с времени, поэтому сортировка по имени - по возрасту; последнее сохранение остаётся всегда
  local root="$1" dirs=() i=0
  mapfile -t dirs < <(find "$root" -mindepth 1 -maxdepth 1 -type d | sort)
  while (( ${#dirs[@]} - i > 1 )) && { (( ${#dirs[@]} - i > RT_LOG_KEEP )) || (( $(du -sk "$root" | cut -f1) > RT_LOG_MAX_MB * 1024 )); }; do
    rm -rf "${dirs[$i]:?}"; i=$((i + 1))
  done
}

# Ждёт, пока сервис compose станет healthy (до <секунд>); для сервисов без домена, которые smoke не видит (EDS: маршрута наружу нет).
# wait_healthy <каталог-релиза> <сервис> [секунд]
wait_healthy() {
  local rel="$1" service="$2" limit="${3:-120}" waited=0 state=""
  while (( waited < limit )); do
    state="$(compose "$rel" ps --format '{{.Health}}' "$service" 2>/dev/null | head -n1 || true)"
    [[ "$state" == healthy ]] && return 0
    sleep 3; waited=$((waited + 3))
  done
  return 1
}

# Проверка из контейнера CRM, что RBAC-файлы читаются (DEPLOY-FETCH-PERMS): crm-api монтирует apps/crm/infra/casbin релиза и работает
# под другим uid, чем deploy; каталог 750 или файл 640 -> PermissionError на каждом запросе с RBAC, а /health остаётся 200 и smoke зелёный.
# crm_rbac_readable <каталог-релиза>: 0 - model.conf и policy.seed.csv читаются, иначе 1 (причина в stderr).
# release_readable <каталог-релиза>: каталоги 755, файлам - чтение для всех. deploy.sh зовёт её сам, до up: релиз мог скачать тик
# прежней версии (до DEPLOY-FETCH-PERMS), а у пользователя deploy umask 027 - каталог 750 закрыл бы casbin контейнеру crm-api
# (другой uid) и откатил бы каждую выкладку на проверке crm_rbac_readable.
release_readable() {
  find "$1" -type d ! -perm -o+rx -exec chmod 755 {} + && find "$1" -type f ! -perm -o+r -exec chmod o+r {} +
}

crm_rbac_readable() {
  compose "$1" exec -T crm-api python -c "
import sys
for f in ('model.conf', 'policy.seed.csv'):
    open('/app/casbin/' + f).read()" >/dev/null || return 1
}

release_dir() { echo "$RT_RELEASES/$1"; }

state_get() { cat "$RT_STATE/$1" 2>/dev/null || true; }

# Дата выкладки релиза (W-REL, версия «Платформа ГГГГ.ММ.ДД»): пишется в каталог релиза при первой выкладке и дальше не
# меняется — повтор деплоя и откат на этот релиз показывают ту же версию. release_date <каталог-релиза>
release_date() {
  local file="$1/.released_at"
  [[ -s "$file" ]] || date -u +%Y-%m-%d > "$file" 2>/dev/null || true
  cat "$file" 2>/dev/null || true
}
state_set() { mkdir -p "$RT_STATE"; printf '%s\n' "$2" > "$RT_STATE/$1"; }

# Помечает тег «откачен»: строка в state/failed_tags. Ночная и дневная (ВЫКЛ-2) выкладки такой sha не берут; ручной deploy - берёт.
# Зовёт и автооткат, и ручной rollback.sh: откаченный владельцем релиз не должен вернуться сам. mark_failed_tag <тег>
mark_failed_tag() {
  local tag="$1"
  [[ "$tag" =~ ^[A-Za-z0-9_.-]+$ ]] || return 0
  mkdir -p "$RT_STATE"
  grep -qxF "$tag" "$RT_STATE/failed_tags" 2>/dev/null || printf '%s\n' "$tag" >> "$RT_STATE/failed_tags"
}

# Удаляет образы rt-* всех тегов, кроме перечисленных (текущий и предыдущий), и каталоги релизов старше пяти.
cleanup_old() {
  local keep_a="$1" keep_b="${2:-}" img
  while read -r img; do
    [[ "$img" == *":$keep_a" || ( -n "$keep_b" && "$img" == *":$keep_b" ) ]] && continue
    docker rmi "$img" >/dev/null 2>&1 || true
  done < <(docker images --format '{{.Repository}}:{{.Tag}}' | grep -E '/rt-(crm-backend|crm-frontend|erp-backend|erp-frontend|cabinet|litellm|platform-bff|platform-web|eds):' || true)
  # shellcheck disable=SC2012
  ls -1t "$RT_RELEASES" 2>/dev/null | tail -n +6 | while read -r old; do
    [[ "$old" == "$keep_a" || "$old" == "$keep_b" ]] || rm -rf "${RT_RELEASES:?}/$old"
  done
}
