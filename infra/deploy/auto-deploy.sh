#!/usr/bin/env bash
# Автовыкладка VPS 1 по таймеру сервера (ВЫКЛ-3, DECISIONS 2026-11-28). Запуск: systemd-таймер раз в 10 минут от пользователя deploy
# (infra/deploy/systemd/, установка - docs/runbooks/deploy.md). Расписание GitHub опаздывает на 6-9 часов, поэтому часы - серверные.
# За один запуск (тик):
#   1. замок state/deploy.lock (тот же берёт ручной deploy.yml: гонки нет); занят - тик пустой;
#   2. state/auto-deploy.paused - пауза, ничего не делаем;
#   3. новейший коммит main с зелёной «CI ok» И статусом коммита `stand-ok` = success (его ставит архитектор через scripts/stand-ok.sh после
#      приёмки ровно этого sha на тестовом стенде; «на прод ничего не идёт, пока не проверено на стенде»; нет статуса - тик пишет
#      «ждёт проверки на стенде» и ничего не делает). stand-ok не кэшируется: читается заново на каждом тике, после проверки образов (до
#      баннера) и перед самой выкладкой, поэтому снятие действует и в окне между приёмкой и выкладкой. GitHub API с обязательным
#      GITHUB_TOKEN (только чтение), ETag-кэш, отступление при сбоях;
#   4. пропуск: равен current_tag, в failed_tags, старше выложенного или расходится с ним;
#   5. образы sha целиком в GHCR (все образы из AUTO_DEPLOY_IMAGES; их собирает .github/workflows/images.yml) - иначе ждём;
#   6. решение (daytime-decision.sh, в любое время суток; DEPLOY-BANNER-SHORT, решение владельца 2026-12-11): в версии относительно выложенной нет
#      миграций (пути миграций всех приложений в разнице compare; изменение apps/erp/backend/requirements*.txt и infra/compose/** тоже считается «миграции возможны»;
#      files в ответе compare - только первая страница и не больше 300, поэтому 300 и больше или отсутствие списка - как «миграции есть») - выкладка сразу,
#      без баннера и без проверки активности (deploy-now-no-migrations); чужой баннер (без отметки state/auto-deploy.banner, например срочный ручной)
#      тик уважает как прежде: не стирает и до его срока не выкладывает;
#      миграции есть или разницу определить не удалось - в Платформе никого нет за 30 минут (activity-check.sh) - сразу (deploy-now), иначе баннер на
#      3 минуты (banner-3m): тик сам ждёт срок в том же запуске под тем же замком (релиз скачивается до баннера) и выкладывает;
#   7. релиз (infra/ этого sha) скачивается тарболом GitHub, проверяется, что это коммит main; deploy.sh (дамп, миграции, up, smoke);
#      сбой после переключения - rollback.sh и sha в failed_tags; три сбоя до переключения - sha в failed_tags; баннер снимается всегда.
# Журнал: state/auto-deploy.log (одна JSON-строка на тик: ts, sha, decision, result, duration_s), состояние: state/auto-deploy.status.json.
# GITHUB_TOKEN обязателен (без него тик пишет no-token и ничего не делает): анонимный лимит 60 запросов/час не покрывает даже штатный день.
# Файл $AUTO_DEPLOY_ENV (GITHUB_TOKEN, при приватных пакетах ещё GHCR_USER, GHCR_TOKEN), chmod 600.
# Файл читается как source и содержит только присваивания. Скрипт можно подключить через source (тесты переопределяют сетевые функции).
# shellcheck shell=bash
set -uo pipefail

AD_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=infra/deploy/lib.sh
source "$AD_HERE/lib.sh"

AD_REPO="${AUTO_DEPLOY_REPO:-nzulkaynarov/RailTech_Platform}"
AD_IMAGES="${AUTO_DEPLOY_IMAGES:-rt-crm-backend rt-erp-backend rt-cabinet rt-litellm rt-platform-bff rt-platform-web rt-eds}"
AD_ENV="${AUTO_DEPLOY_ENV:-$RT_ROOT/auto-deploy.env}"
AD_CACHE="${AUTO_DEPLOY_CACHE:-$RT_STATE/auto-deploy.cache}"
AD_LOG="$RT_STATE/auto-deploy.log"
AD_MAX_ATTEMPTS="${AUTO_DEPLOY_MAX_ATTEMPTS:-3}"
AD_BANNER_LEAD=180   # баннер для людей - за 3 минуты до выкладки (минуты в файле предупреждения - те же 3: текст «работа прервётся на 2-3 минуты»)
AD_SCAN_LIMIT=8   # сколько незелёных коммитов проверять за тик. Худший тик с токеном: 1 commits + 8 check-runs + до 30 statuses + 1 stand-ok перед баннером
                  # + 1 compare + 1 stand-ok перед выкладкой + 1 tarball = 43 запроса; 6 тиков в час = 258 из 5000 (304 с токеном лимит не тратит)

AD_SHA="-"; AD_DECISION="-"; AD_RESULT="-"; AD_T0=0; CAND=""; REL=""

now_epoch() { echo "${AD_NOW:-$(date +%s)}"; }

# ---------- журнал и статус ----------
rotate_log() {
  local size
  size="$(stat -c %s "$AD_LOG" 2>/dev/null || echo 0)"
  [[ "$size" -lt 524288 ]] && return 0
  rm -f "$AD_LOG.3"; [[ -f "$AD_LOG.2" ]] && mv -f "$AD_LOG.2" "$AD_LOG.3"
  [[ -f "$AD_LOG.1" ]] && mv -f "$AD_LOG.1" "$AD_LOG.2"
  mv -f "$AD_LOG" "$AD_LOG.1"
}

journal() {
  local now ts
  now="$(now_epoch)"; ts="$(date -u -d "@$now" +%Y-%m-%dT%H:%M:%SZ)"
  mkdir -p "$RT_STATE"; rotate_log
  printf '{"ts":"%s","sha":"%s","decision":"%s","result":"%s","duration_s":%s}\n' \
    "$ts" "$AD_SHA" "$AD_DECISION" "$AD_RESULT" "$((now - AD_T0))" >> "$AD_LOG"
  local paused=false tmp="$RT_STATE/.auto-deploy.status.$$"
  [[ -e "$RT_STATE/auto-deploy.paused" ]] && paused=true
  printf '{"ts":"%s","paused":%s,"current_tag":"%s","previous_tag":"%s","last_sha":"%s","last_decision":"%s","last_result":"%s","last_deploy_ts":"%s"}\n' \
    "$ts" "$paused" "$(state_get current_tag | tr -d '[:space:]')" "$(state_get previous_tag | tr -d '[:space:]')" \
    "$AD_SHA" "$AD_DECISION" "$AD_RESULT" "$(state_get auto-deploy.last_deploy | tr -d '[:space:]')" > "$tmp" && mv -f "$tmp" "$RT_STATE/auto-deploy.status.json"
}

# ---------- сеть (тесты переопределяют) ----------
# GitHub API: api_get <путь-внутри-репозитория> - тело в stdout, код 0 при успехе. Условные запросы (ETag) не тратят лимит только с токеном (GITHUB_TOKEN обязателен); анонимно каждый тратит.
api_get() {
  local path="$1" key body etagf hdr code etag authf=""
  key="$(printf '%s' "$path" | sha256sum | cut -c1-24)"
  mkdir -p "$AD_CACHE"
  body="$AD_CACHE/$key.body"; etagf="$AD_CACHE/$key.etag"; hdr="$(mktemp)"
  local args=(-sS --max-time 30 -D "$hdr" -o "$body.new" -w '%{http_code}' -H 'Accept: application/vnd.github+json' -H 'X-GitHub-Api-Version: 2022-11-28')
  if [[ -n "${GITHUB_TOKEN:-}" ]]; then
    authf="$(mktemp)"; chmod 600 "$authf"; printf 'Authorization: Bearer %s\n' "$GITHUB_TOKEN" > "$authf"; args+=(-H "@$authf")
  fi
  [[ -s "$etagf" && -s "$body" ]] && args+=(-H "If-None-Match: $(cat "$etagf")")
  code="$(curl "${args[@]}" "https://api.github.com/repos/$AD_REPO/$path" 2>/dev/null)" || code=000
  etag="$(grep -i '^etag:' "$hdr" | head -n1 | sed 's/^[^:]*: *//' | tr -d '\r')"
  rm -f "$hdr" ${authf:+"$authf"}
  case "$code" in
    200) mv -f "$body.new" "$body"; if [[ -n "$etag" ]]; then printf '%s' "$etag" > "$etagf"; else rm -f "$etagf"; fi; cat "$body" ;;
    304) rm -f "$body.new"; cat "$body" ;;
    *) rm -f "$body.new"; echo "api $path: HTTP $code" >&2; return 1 ;;
  esac
}

# Все образы sha на месте в GHCR (HEAD манифеста каждого; анонимно, для приватных - GHCR_USER и GHCR_TOKEN).
ghcr_images_complete() {
  local sha="$1" owner img scopes=() tok code auth=()
  owner="$(tr '[:upper:]' '[:lower:]' <<<"${AD_REPO%%/*}")"
  for img in $AD_IMAGES; do scopes+=(--data-urlencode "scope=repository:$owner/$img:pull"); done
  [[ -n "${GHCR_USER:-}" && -n "${GHCR_TOKEN:-}" ]] && auth=(-u "$GHCR_USER:$GHCR_TOKEN")
  tok="$(curl -sS --max-time 20 -G "${auth[@]}" --data-urlencode "service=ghcr.io" "${scopes[@]}" https://ghcr.io/token 2>/dev/null \
    | python3 -I -c 'import sys,json; print(json.load(sys.stdin).get("token",""))' 2>/dev/null)" || tok=""
  [[ -n "$tok" ]] || { echo "ghcr: нет токена доступа" >&2; return 2; }
  for img in $AD_IMAGES; do
    code="$(curl -sS -I --max-time 20 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $tok" \
      -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.docker.distribution.manifest.list.v2+json' \
      "https://ghcr.io/v2/$owner/$img/manifests/$sha" 2>/dev/null)" || code=000
    case "$code" in
      200) ;;
      404) echo "ghcr: нет образа $img:$sha" >&2; return 1 ;;
      *) echo "ghcr: $img:$sha - HTTP $code" >&2; return 2 ;;
    esac
  done
  return 0
}

# Кладёт infra/ этого sha в $RT_RELEASES/<sha>; печатает ничего, путь - в REL. Тарбол GitHub: sha обязан быть в имени каталога.
fetch_release() {
  local sha="$1" work src top
  REL="$RT_RELEASES/$sha"
  [[ -f "$REL/infra/deploy/deploy.sh" ]] && return 0
  mkdir -p "$RT_RELEASES"
  work="$(mktemp -d "$RT_RELEASES/.fetch.XXXXXX")" || return 1
  src="$work/src.tgz"
  local args=(-fsSL --max-time 600 -o "$src")
  local authf=""
  if [[ -n "${GITHUB_TOKEN:-}" ]]; then
    authf="$(mktemp)"; chmod 600 "$authf"; printf 'Authorization: Bearer %s\n' "$GITHUB_TOKEN" > "$authf"; args+=(-H "@$authf")
  fi
  curl "${args[@]}" "https://api.github.com/repos/$AD_REPO/tarball/$sha" 2>/dev/null; local rc=$?
  [[ -z "$authf" ]] || rm -f "$authf"
  if [[ $rc -ne 0 ]]; then rm -rf "$work"; echo "tarball $sha: curl $rc" >&2; return 1; fi
  top="$(tar -tzf "$src" 2>/dev/null | head -n1 | cut -d/ -f1)"
  if [[ -z "$top" || "$top" != *"-${sha:0:7}" ]]; then rm -rf "$work"; echo "tarball $sha: каталог '$top' не соответствует коммиту" >&2; return 1; fi
  mkdir -p "$work/x"
  tar -xzf "$src" -C "$work/x" --strip-components=1 --wildcards \
    "$top/infra/*" "$top/apps/crm/infra/casbin/*" "$top/packages/contracts/mcp-tools.json" "$top/scripts/maintenance-notice.sh" 2>/dev/null
  if [[ ! -f "$work/x/infra/deploy/deploy.sh" ]]; then rm -rf "$work"; echo "tarball $sha: нет infra/deploy/deploy.sh" >&2; return 1; fi
  rm -rf "$REL"; mv "$work/x" "$REL"; rm -rf "$work"
  return 0
}

# ---------- действия на сервере (тесты переопределяют) ----------
activity_count() { bash "$AD_HERE/activity-check.sh"; }
run_deploy() { bash "$REL/infra/deploy/deploy.sh" "$1" >"$RT_STATE/auto-deploy.deploy.log" 2>&1; }
run_rollback() { bash "$REL/infra/deploy/rollback.sh" >>"$RT_STATE/auto-deploy.deploy.log" 2>&1; }
notice_script() { echo "${AD_NOTICE_SCRIPT:-$AD_HERE/../../scripts/maintenance-notice.sh}"; }
banner_set() { MAINTENANCE_DIR="$RT_MAINTENANCE_DIR" bash "$(notice_script)" set "$1" 3 planned >/dev/null; }
# Ждёт указанный момент (epoch); тесты переопределяют. Баннер для людей виден до выкладки, выкладка - ровно в срок.
# sleep в фоне и wait: сигнал (TERM/INT) обрабатывается сразу, а не после окончания sleep.
banner_wait() { local s=$(( $1 - $(now_epoch) )); [[ $s -le 0 ]] && return 0; sleep "$s" & BW_PID=$!; wait "$BW_PID"; BW_PID=""; return 0; }
# Тик убит во время ожидания баннера: свой баннер снимается, выкладки нет.
on_banner_signal() { [[ -z "${BW_PID:-}" ]] || kill "$BW_PID" 2>/dev/null; own_banner_clear; AD_RESULT="interrupted"; journal; exit 143; }
banner_clear() { rm -f "$RT_MAINTENANCE_DIR/maintenance.json" "$RT_STATE/auto-deploy.banner" 2>/dev/null || true; }
# Баннер, поставленный этим скриптом, помечен файлом; при отмене выкладки (снят stand-ok, сбой API) снимаем только свой.
own_banner_clear() { [[ -f "$RT_STATE/auto-deploy.banner" ]] && banner_clear; return 0; }

# ---------- разбор данных ----------
# stdout: sha коммитов main, новые сверху
commit_shas() { python3 -I -c 'import sys,json
for c in json.load(sys.stdin): print(c["sha"])' 2>/dev/null; }
# stdin: check-runs «CI ok»; печатает true, если самый свежий прогон completed/success
ci_green() { python3 -I -c 'import sys,json
r=sorted(json.load(sys.stdin).get("check_runs",[]),key=lambda x:x.get("started_at") or "")
print("true" if r and r[-1].get("status")=="completed" and r[-1].get("conclusion")=="success" else "false")' 2>/dev/null || echo false; }
# stdin: ответ compare; печатает «статус миграции». GitHub отдаёт список files только на ПЕРВОЙ странице и не больше 300 файлов на всю разницу
# (per_page и page листают коммиты; на страницах 2+ files нет), поэтому запрос один. миграции: 1 - среди путей (и прежних имён) есть путь
# миграции (Alembic CRM/EDS: .../alembic/versions/, Django ERP и rt-bus: .../migrations/) или путь, меняющий зависимости с собственными
# миграциями (apps/erp/backend/requirements*.txt - подъём Django и contrib; infra/compose/** - версии образов с базами), либо files нет /
# не список / 300 и больше (ответ мог быть обрезан) - безопасная сторона; иначе 0.
compare_page() { python3 -I -c 'import sys,json,re
d=json.load(sys.stdin); f=d.get("files")
if not isinstance(f,list) or len(f)>=300: print(d.get("status",""), 1); sys.exit(0)
rx=re.compile(r"(^|/)(migrations|alembic/versions)/|^apps/erp/backend/requirements[^/]*\.txt$|^infra/compose/")
m=any(rx.search(x.get("filename") or "") or rx.search(x.get("previous_filename") or "") for x in f)
print(d.get("status",""), 1 if m else 0)' 2>/dev/null; }
# Разница выложенной версии и кандидата: CMP_STATUS (ahead|behind|identical|diverged|"" - не разобрать) и CMP_MIG (0 - миграций нет, 1 - есть или
# определить не удалось: безопасная сторона). Один запрос первой страницы (per_page=1: ответ легче, files те же). 0 - разобрано, 1 - сбой API.
# Первая выкладка (cur пуст): разницы нет, CMP_MIG=1.
compare_diff() {
  local cur="$1" cand="$2" line st m
  CMP_STATUS=""; CMP_MIG=1
  [[ -n "$cur" ]] || { CMP_STATUS=ahead; return 0; }
  line="$(api_get "compare/$cur...$cand?per_page=1")" || return 1
  read -r st m <<<"$(compare_page <<<"$line")"
  CMP_STATUS="${st:-}"
  [[ "$CMP_STATUS" == ahead && "${m:-1}" == 0 ]] && CMP_MIG=0
  return 0
}
# stdin: statuses коммита (новые сверху); true, если у самого свежего статуса контекста stand-ok состояние success
stand_ok() { python3 -I -c 'import sys,json
r=[x for x in json.load(sys.stdin) if x.get("context")=="stand-ok"]
r.sort(key=lambda x:x.get("created_at") or "")
print("true" if r and r[-1].get("state")=="success" else "false")' 2>/dev/null || echo false; }
# stdin: maintenance.json; печатает «начало_epoch конец_epoch» или «- -»
banner_window() { python3 -I -c 'import sys,json,datetime
try:
    d=json.load(sys.stdin); s=int(datetime.datetime.fromisoformat(d["starts_at"]).timestamp()); m=int(d.get("minutes",20))
    print(s, s+m*60)
except Exception:
    print("- -")'; }

backoff_active() {
  local f="$RT_STATE/auto-deploy.backoff" n until
  [[ -f "$f" ]] || return 1
  read -r n until < "$f" || return 1
  [[ "${until:-0}" -gt "$(now_epoch)" ]]
}
backoff_fail() {
  local f="$RT_STATE/auto-deploy.backoff" n=0 until delay
  [[ -f "$f" ]] && read -r n until < "$f"
  n=$(( ${n:-0} + 1 )); delay=$(( 300 * (1 << (n > 4 ? 4 : n)) )); [[ $delay -gt 3600 ]] && delay=3600
  printf '%s %s\n' "$n" "$(( $(now_epoch) + delay ))" > "$f"
}

# Кандидат: новейший коммит main с зелёной «CI ok» и статусом stand-ok; дойдя до current_tag, возвращает его (новее годного нет). 0 - есть CAND
# (пусто - нет годного), 1 - сбой API. WAIT_STAND - новейший коммит с зелёной «CI ok», но без stand-ok (ждёт проверки на стенде).
find_candidate() {
  local cur="$1" list c json checked=0
  CAND=""; WAIT_STAND=""
  list="$(api_get "commits?sha=main&per_page=30" | commit_shas)" && [[ -n "$list" ]] || return 1
  for c in $list; do
    if [[ "$c" == "$cur" ]]; then CAND="$cur"; return 0; fi
    if [[ ! -f "$AD_CACHE/green.$c" ]]; then
      (( checked >= AD_SCAN_LIMIT )) && break
      checked=$((checked + 1))
      json="$(api_get "commits/$c/check-runs?check_name=CI%20ok&filter=latest&per_page=100")" || return 1
      if [[ "$(ci_green <<<"$json")" == true ]]; then mkdir -p "$AD_CACHE"; : > "$AD_CACHE/green.$c"; else continue; fi
    fi
    # stand-ok не кэшируется: снятие (failure позже success) должно действовать сразу
    json="$(api_get "commits/$c/statuses?per_page=100")" || return 1
    if [[ "$(stand_ok <<<"$json")" != true ]]; then [[ -n "$WAIT_STAND" ]] || WAIT_STAND="$c"; continue; fi
    CAND="$c"; return 0
  done
  return 0
}

# stand-ok кандидата прямо сейчас, без кэша: 0 - стоит, 1 - снят или не поставлен, 2 - сбой API
stand_still_ok() {
  local json
  json="$(api_get "commits/$1/statuses?per_page=100")" || return 2
  [[ "$(stand_ok <<<"$json")" == true ]]
}

attempts_get() {
  local s="" n=0
  [[ -f "$RT_STATE/auto-deploy.attempts" ]] && read -r s n < "$RT_STATE/auto-deploy.attempts"
  if [[ "$s" == "$1" ]]; then echo "${n:-0}"; else echo 0; fi
}
attempts_set() { printf '%s %s\n' "$1" "$2" > "$RT_STATE/auto-deploy.attempts"; }

# ---------- один тик ----------
run_tick() {
  local cur cand now activity=0 banner=- banner_end=- bw decision at mig=1 start
  now="$(now_epoch)"
  if [[ -e "$RT_STATE/auto-deploy.paused" ]]; then AD_DECISION=paused; AD_RESULT=idle; return 0; fi
  if [[ -z "${GITHUB_TOKEN:-}" ]]; then AD_DECISION="no-token"; AD_RESULT="нужен GITHUB_TOKEN в auto-deploy.env"; return 0; fi
  if backoff_active; then AD_DECISION="api-backoff"; AD_RESULT=idle; return 0; fi
  cur="$(state_get current_tag | tr -d '[:space:]')"
  if ! find_candidate "$cur"; then own_banner_clear; backoff_fail; AD_DECISION="api-unavailable"; AD_RESULT=idle; return 0; fi
  rm -f "$RT_STATE/auto-deploy.backoff"
  cand="$CAND"
  if [[ -n "$WAIT_STAND" && ( -z "$cand" || "$cand" == "$cur" ) ]]; then
    # есть более новый зелёный sha, но архитектор ещё не принял его на стенде: на прод ничего не идёт
    own_banner_clear
    AD_SHA="$WAIT_STAND"; AD_DECISION="wait-stand"; AD_RESULT="ждёт проверки на стенде"; return 0
  fi
  if [[ -z "$cand" ]]; then AD_DECISION="no-green-main"; AD_RESULT=idle; return 0; fi
  AD_SHA="$cand"
  if [[ "$cand" == "$cur" ]]; then
    AD_DECISION="up-to-date"; AD_RESULT=idle
    # выкладывать нечего, а баннер давно отыграл (откат, ручная выкладка) - не оставляем висеть
    if [[ -f "$RT_MAINTENANCE_DIR/maintenance.json" ]]; then
      bw="$(banner_window < "$RT_MAINTENANCE_DIR/maintenance.json")"; read -r banner banner_end <<<"$bw"
      [[ "$banner" == - || "$now" -gt "$banner_end" ]] && banner_clear
    fi
    return 0
  fi
  if grep -qxF "$cand" "$RT_STATE/failed_tags" 2>/dev/null; then AD_DECISION="skip-failed"; AD_RESULT=idle; return 0; fi
  compare_diff "$cur" "$cand" || { own_banner_clear; backoff_fail; AD_DECISION="api-unavailable"; AD_RESULT=idle; return 0; }
  case "$CMP_STATUS" in
    ahead) ;;
    behind|identical) AD_DECISION="skip-older"; AD_RESULT=idle; return 0 ;;
    *) AD_DECISION="skip-diverged"; AD_RESULT=idle; return 0 ;;
  esac
  mig="$CMP_MIG"
  ghcr_images_complete "$cand"; case $? in
    0) ;;
    1) AD_DECISION="wait-images"; AD_RESULT=idle; return 0 ;;
    *) AD_DECISION="ghcr-unavailable"; AD_RESULT=idle; return 0 ;;
  esac

  # stand-ok перечитывается заново: его могли снять после того, как кандидат выбран (ожидание образов, прошлый тик с баннером)
  stand_still_ok "$cand"; case $? in
    0) ;;
    1) own_banner_clear; AD_DECISION="stand-revoked"; AD_RESULT="stand-ok снят"; return 0 ;;
    *) own_banner_clear; backoff_fail; AD_DECISION="api-unavailable"; AD_RESULT=idle; return 0 ;;
  esac

  # Баннер, поставленный прежним тиком, который не дожил до выкладки, учитывается; активность читается, только если она нужна решению
  # (миграции есть и действующего баннера нет): без миграций выкладка идёт сразу в любой час.
  if [[ -f "$RT_MAINTENANCE_DIR/maintenance.json" ]]; then
    bw="$(banner_window < "$RT_MAINTENANCE_DIR/maintenance.json")"; read -r banner banner_end <<<"$bw"
  fi
  # Чужой баннер (поставлен не тиком: нет отметки) уважается как прежде, независимо от миграций: не стирается, до его срока выкладки нет.
  if [[ "$banner" != - && "$now" -le "$banner_end" && ! -f "$RT_STATE/auto-deploy.banner" ]]; then mig=1; fi
  if [[ "$mig" == 1 ]] && { [[ "$banner" == - ]] || [[ "$now" -gt "$banner_end" ]]; }; then
    activity="$(activity_count)" || { AD_DECISION="activity-unknown"; AD_RESULT=idle; return 0; }
  fi
  decision="$(bash "$AD_HERE/daytime-decision.sh" deploy 0 "$activity" "$banner" "$now" "$banner_end" "$mig")" \
    || { AD_DECISION="decision-error"; AD_RESULT=error; return 0; }
  case "$decision" in
    banner)
      # Баннер на 3 минуты (время в файле - целая минута, от 3 до 4 минут вперёд), затем тик сам ждёт срок: он идёт раз в 10 минут, и отдельного
      # тика на выкладку ждать нельзя. Релиз скачивается до баннера, чтобы выкладка началась в срок.
      fetch_release "$cand" >/dev/null 2>&1 || true
      now="$(now_epoch)"   # скачивание могло занять минуты: срок баннера - от момента постановки, иначе он прошёл бы (и ушёл на завтра)
      start=$(( ( (now + AD_BANNER_LEAD + 59) / 60 ) * 60 ))
      at="$(TZ=Asia/Tashkent date -d "@$start" +%H:%M)"
      if ! banner_set "$at"; then AD_DECISION="banner-failed"; AD_RESULT=error; return 0; fi
      : > "$RT_STATE/auto-deploy.banner"
      AD_DECISION="banner-3m"
      trap on_banner_signal TERM INT
      banner_wait "$start"
      trap - TERM INT
      if [[ -e "$RT_STATE/auto-deploy.paused" ]]; then own_banner_clear; AD_RESULT="paused"; return 0; fi
      ;;
    wait) AD_DECISION="wait-banner"; AD_RESULT=idle; return 0 ;;
    deploy-now|deploy-now-no-migrations|deploy-due) AD_DECISION="$decision" ;;
    *) AD_DECISION="$decision"; AD_RESULT=idle; return 0 ;;
  esac
  do_deploy "$cand"
}

do_deploy() {
  local sha="$1" after prev n
  if ! fetch_release "$sha"; then
    n=$(( $(attempts_get "$sha") + 1 )); attempts_set "$sha" "$n"
    AD_RESULT="fetch-failed"
    [[ $n -ge $AD_MAX_ATTEMPTS ]] && { mark_failed_tag "$sha"; AD_RESULT="gave-up"; }
    banner_clear; return 0
  fi
  # последняя проверка перед выкладкой: тарбол мог качаться долго
  stand_still_ok "$sha"; case $? in
    0) ;;
    1) AD_DECISION="stand-revoked"; AD_RESULT="stand-ok снят"; banner_clear; return 0 ;;
    *) AD_DECISION="api-unavailable"; AD_RESULT=idle; backoff_fail; banner_clear; return 0 ;;
  esac
  if [[ -n "${GHCR_USER:-}" && -n "${GHCR_TOKEN:-}" ]]; then
    printf '%s' "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin >/dev/null 2>&1 || log "docker login ghcr.io не удался"
  fi
  if run_deploy "$sha"; then
    AD_RESULT=ok; rm -f "$RT_STATE/auto-deploy.attempts"
    date -u -d "@$(now_epoch)" +%Y-%m-%dT%H:%M:%SZ > "$RT_STATE/auto-deploy.last_deploy"
  else
    after="$(state_get current_tag | tr -d '[:space:]')"; prev="$(state_get previous_tag | tr -d '[:space:]')"
    if [[ "$after" == "$sha" && -n "$prev" && "$prev" != "$sha" ]]; then
      mark_failed_tag "$sha"
      if run_rollback; then AD_RESULT="rolled-back"; else AD_RESULT="rollback-failed"; fi
      date -u -d "@$(now_epoch)" +%Y-%m-%dT%H:%M:%SZ > "$RT_STATE/auto-deploy.last_deploy"
    else
      n=$(( $(attempts_get "$sha") + 1 )); attempts_set "$sha" "$n"
      AD_RESULT="failed-before-switch"
      [[ $n -ge $AD_MAX_ATTEMPTS ]] && { mark_failed_tag "$sha"; AD_RESULT="gave-up"; }
    fi
  fi
  [[ -n "${GHCR_USER:-}" ]] && docker logout ghcr.io >/dev/null 2>&1
  banner_clear
  return 0
}

main() {
  AD_T0="$(now_epoch)"
  mkdir -p "$RT_STATE"
  # shellcheck disable=SC1090
  [[ -f "$AD_ENV" ]] && source "$AD_ENV"
  exec 9>"$RT_STATE/deploy.lock"
  if ! flock -n 9; then AD_DECISION=locked; AD_RESULT=idle; journal; return 0; fi
  run_tick || AD_RESULT=error
  journal
  flock -u 9
  return 0
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
