#!/usr/bin/env bash
# Тест auto-deploy.sh (ВЫКЛ-3): таблица случаев со стабами API, GHCR, часов, активности и deploy.sh. Запуск: bash этот-файл
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
script="$here/../auto-deploy.sh"
root_tmp="$(mktemp -d)"; trap 'rm -rf "$root_tmp"' EXIT
fails=0
A=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa   # выложен
B=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb   # новый зелёный
C=cccccccccccccccccccccccccccccccccccccccc   # новейший, красный
M1=1111111111111111111111111111111111111111  # прежний коммит самого main (first-parent)
M2=2222222222222222222222222222222222222222  # слияние PR в main
H=3333333333333333333333333333333333333333   # голова влитой ветки PR
branch_commits() { local i; for ((i = $1; i >= 1; i--)); do printf '%040d ' "$((9000 + i))"; done; }  # промежуточные коммиты ветки, новые сверху
NIGHT=$(date -u -d '2026-11-27 20:00' +%s)    # 01:00 Ташкент
DAY=$(date -u -d '2026-11-28 07:00' +%s)      # 12:00 Ташкент

new_case() { # <имя>: чистое состояние; current_tag = A
  T="$root_tmp/$1"; rm -rf "$T"; mkdir -p "$T/state"
  export RT_ROOT="$T" RT_STATE="$T/state" RT_RELEASES="$T/releases" RT_MAINTENANCE_DIR="$T/maint"
  echo "$A" > "$T/state/current_tag"
  CASE="$1"
  unset FX_API_FAIL FX_ACTIVITY_RC FX_NO_TOKEN FX_STAND_FLIP FX_NO_FILES FX_FILES_RENAMED FX_ROLLBACK_FAIL FX_FETCH_SECS FX_TERM_IN_WAIT FX_PARENTS FX_COMMITS_FAIL_PAGE FX_DOOR; unset FX_FOREIGN_GREEN FX_FOREIGN_STAND FX_FOREIGN_REVOKE FX_REVOKED FX_COMMITS_EMPTY_PAGE FX_COMPARE_MAP FX_CI_APP FX_LOGIN AD_CI_APP_SLUG AD_STAND_OK_LOGINS; export FX_COMMITS="$C $B $A" FX_GREEN="$B $A" FX_STAND="$B $A" FX_COMPARE=ahead FX_FILES="apps/crm/backend/app/main.py docs/README.md" FX_IMAGES=0 FX_ACTIVITY=0 FX_DEPLOY=ok
  : > "$T/calls"
}
# Список коммитов как у GitHub: все достижимые из main, новые сверху, у каждого parents; страницы per_page/page. По умолчанию история линейная
# (родитель - следующий в списке); FX_PARENTS="sha=родитель1,родитель2 ..." задаёт родителей слияний и коммитов веток.
fake_commits() {
  [[ "$1" != *"&page=${FX_COMMITS_FAIL_PAGE:-none}" ]] || return 1
  [[ "$1" != *"&page=${FX_COMMITS_EMPTY_PAGE:-none}" ]] || { echo '[]'; return 0; }
  python3 -I - "$1" "$FX_COMMITS" "${FX_PARENTS:-}" <<'PY'
import json, sys, urllib.parse
path, commits, over = sys.argv[1:]
q = urllib.parse.parse_qs(path.split("?", 1)[1])
per, page = int(q.get("per_page", ["30"])[0]), int(q.get("page", ["1"])[0])
c = commits.split()
parents = {s: c[i + 1:i + 2] for i, s in enumerate(c)}
parents.update({k: v.split(",") for k, v in (x.split("=") for x in over.split())})
print(json.dumps([{"sha": s, "parents": [{"sha": x} for x in parents[s]]} for s in c[(page - 1) * per:page * per]]))
PY
}
# Отметки, как их отдаёт GitHub: у check-run есть приложение-издатель, у статуса - автор. FX_CI_APP и FX_LOGIN - свои издатели (по умолчанию
# приложение CI и владелец репозитория acme); FX_FOREIGN_* - те же отметки от посторонних.
fake_check() { printf '{"app":{"slug":"%s"},"status":"completed","conclusion":"%s","started_at":"%s"}' "$1" "$2" "${3:-2026-11-27T10:00:00Z}"; }
fake_status() { printf '{"context":"%s","state":"%s","created_at":"%s","creator":{"login":"%s"}}' "$1" "$2" "$3" "$4"; }
fake_checks() { # <sha>
  local own=failure
  [[ " $FX_GREEN " != *" $1 "* ]] || own=success
  printf '{"check_runs":[%s' "$(fake_check "${FX_CI_APP:-github-actions}" "$own")"
  [[ " ${FX_FOREIGN_GREEN:-} " != *" $1 "* ]] || printf ',%s' "$(fake_check other-app success 2026-11-27T11:00:00Z)"
  printf ']}'
}
fake_statuses() { # <sha> <снят ли stand-ok посреди тика>
  local me="${FX_LOGIN:-acme}"
  printf '[%s' "$(fake_status ci success 2026-11-27T09:00:00Z "$me")"
  if [[ " $FX_STAND " == *" $1 "* || -n "$2" ]]; then printf ',%s' "$(fake_status stand-ok success 2026-11-27T10:00:00Z "$me")"; fi
  if [[ " ${FX_REVOKED:-} " == *" $1 "* || -n "$2" ]]; then printf ',%s' "$(fake_status stand-ok failure 2026-11-27T11:00:00Z "$me")"; fi
  [[ " ${FX_FOREIGN_STAND:-} " != *" $1 "* ]] || printf ',%s' "$(fake_status stand-ok success 2026-11-27T12:00:00Z stranger)"
  [[ " ${FX_FOREIGN_REVOKE:-} " != *" $1 "* ]] || printf ',%s' "$(fake_status stand-ok failure 2026-11-27T12:00:00Z stranger)"
  printf ']'
}
tick() { # <epoch>: один запуск auto-deploy.sh с подменёнными сетью и действиями
  (
    export AD_NOW="$1" AUTO_DEPLOY_ENV=/nonexistent AUTO_DEPLOY_REPO=acme/platform
    if [[ -n "${FX_NO_TOKEN:-}" ]]; then unset GITHUB_TOKEN; else export GITHUB_TOKEN=test-token; fi
    # shellcheck source=infra/deploy/auto-deploy.sh
    source "$script"
    api_get() {
      [[ -z "${FX_API_FAIL:-}" ]] || return 1
      case "$1" in
        commits\?*) echo "$1" >> "$T/commit_calls"; fake_commits "$1" ;;
        commits/*/check-runs*) local c="${1#commits/}"; c="${c%%/*}"; fake_checks "$c" ;;
        commits/*/statuses*) local c="${1#commits/}"; c="${c%%/*}"
          local n flip=""; n="$(cat "$T/stand_calls" 2>/dev/null || echo 0)"; echo $((n + 1)) > "$T/stand_calls"
          # FX_STAND_FLIP: после этого числа обращений к statuses stand-ok «снимают» (имитация снятия посреди тика)
          [[ -z "${FX_STAND_FLIP:-}" || $((n + 1)) -le $FX_STAND_FLIP ]] || flip=1
          fake_statuses "$c" "$flip" ;;
        compare/*) # FX_FILES - пути файлов разницы (через пробел), постранично по 100, как у GitHub; FX_FILES_RENAMED - прежнее имя первого файла; FX_NO_FILES - ответ без списка файлов
          echo "compare $1" >> "$T/compare_calls"
          # как у GitHub: files только на первой странице (страницы листают коммиты) и не больше 300 на всю разницу
          local all=($FX_FILES) i from=0 f=1 lim=300
          [[ "$1" != *"&page="* ]] || lim=0
          local status="$FX_COMPARE" pair="${1#compare/}" m
          pair="${pair%%\?*}"
          for m in ${FX_COMPARE_MAP:-}; do [[ "${m%=*}" != "$pair" ]] || status="${m#*=}"; done
          printf '{"status":"%s"' "$status"
          if [[ -z "${FX_NO_FILES:-}" ]]; then
            printf ',"files":['
            for ((i = from; i < lim && i < ${#all[@]}; i++)); do
              [[ $f == 1 ]] || printf ','; f=0
              if [[ -n "${FX_FILES_RENAMED:-}" && $i == 0 ]]; then printf '{"filename":"%s","previous_filename":"%s"}' "${all[$i]}" "$FX_FILES_RENAMED"; else printf '{"filename":"%s"}' "${all[$i]}"; fi
            done
            printf ']'
          fi
          printf '}' ;;
        *) return 1 ;;
      esac
    }
    ghcr_images_complete() { echo "ghcr $1" >> "$T/calls"; return "$FX_IMAGES"; }
    fetch_release() { REL="$RT_RELEASES/$1"; [[ -d "$REL" ]] && return 0; mkdir -p "$REL"; echo "fetch $1" >> "$T/calls"; [[ -z "${FX_FETCH_SECS:-}" ]] || { AD_NOW=$((AD_NOW + FX_FETCH_SECS)); export AD_NOW; }; }
    activity_count() { echo "activity" >> "$T/calls"; echo "$FX_ACTIVITY"; return "${FX_ACTIVITY_RC:-0}"; }
    # как настоящий banner_set (3 минуты), но с «сейчас» из AD_NOW
    banner_set() { MAINTENANCE_NOW="@$AD_NOW" MAINTENANCE_DIR="$RT_MAINTENANCE_DIR" bash "$here/../../../scripts/maintenance-notice.sh" set "$1" 3 planned >/dev/null; }
    # ожидание срока баннера: часы теста перескакивают к сроку (в файле предупреждения баннер уже стоит)
    banner_wait() { echo "wait-until +$(( $1 - AD_NOW ))" >> "$T/calls"; AD_NOW="$1"; export AD_NOW; cp "$RT_MAINTENANCE_DIR/maintenance.json" "$T/banner_during_wait" 2>/dev/null; [[ -z "${FX_PAUSE_IN_WAIT:-}" ]] || touch "$RT_STATE/auto-deploy.paused"; [[ -z "${FX_TERM_IN_WAIT:-}" ]] || kill -TERM "$BASHPID"; }
    run_deploy() {
      echo "deploy $1" >> "$T/calls"
      [[ -z "${FX_DOOR:-}" ]] || echo "$FX_DOOR" > "$RT_STATE/door_closed_s"
      case "$FX_DEPLOY" in
        ok) echo "$A" > "$RT_STATE/previous_tag"; echo "$1" > "$RT_STATE/current_tag"; return 0 ;;
        smoke-fail) echo "$A" > "$RT_STATE/previous_tag"; echo "$1" > "$RT_STATE/current_tag"; return 1 ;;
        pre-fail) return 1 ;;
      esac
    }
    run_rollback() { echo "rollback" >> "$T/calls"; [[ -z "${FX_DOOR:-}" ]] || echo "$FX_DOOR" > "$RT_STATE/door_closed_s"; cp "$RT_STATE/previous_tag" "$RT_STATE/current_tag"; [[ "${FX_ROLLBACK_FAIL:-}" != 1 ]]; }
    main
  )
}
last() { tail -n1 "$T/state/auto-deploy.log"; }
field() { python3 -I -c 'import sys,json; print(json.loads(sys.argv[1])[sys.argv[2]])' "$(last)" "$1"; }
check() { # <описание> <ожидание-decision> <ожидание-result>
  local d r; d="$(field decision)"; r="$(field result)"
  if [[ "$d" != "$2" || "$r" != "$3" ]]; then echo "FAIL [$CASE] $1: decision=$d result=$r, ожидали $2/$3"; fails=$((fails + 1)); fi
}
expect_calls() { # <описание> <ожидаемые строки через ;>
  local got want; got="$(paste -sd';' "$T/calls")"; want="$2"
  if [[ "$got" != "$want" ]]; then echo "FAIL [$CASE] $1: вызовы '$got', ожидали '$want'"; fails=$((fails + 1)); fi
}
assert() { # <описание> <условие-команда...>
  local what="$1"; shift
  "$@" || { echo "FAIL [$CASE] $what"; fails=$((fails + 1)); }
}

new_case nothing-new; FX_COMMITS="$A"; tick "$NIGHT"
check "нет нового коммита" up-to-date idle; expect_calls "ничего не делаем" ""

new_case newest-red; FX_COMMITS="$C $A"; FX_GREEN="$A"; tick "$NIGHT"
check "новейший красный, зелёный - выложенный" up-to-date idle

new_case night-new; tick "$NIGHT"
check "новый зелёный ночью, миграций нет" deploy-now-no-migrations ok; expect_calls "образы, релиз, deploy" "ghcr $B;fetch $B;deploy $B"
assert "current_tag обновлён" test "$(cat "$T/state/current_tag")" = "$B"
assert "баннер снят" test ! -e "$T/maint/maintenance.json"
assert "замера не было - null" grep -q '"door_closed_s":null}' "$T/state/auto-deploy.log"
assert "status.json есть" test -s "$T/state/auto-deploy.status.json"
assert "в журнале sha и duration" bash -c "grep -q '\"sha\":\"$B\"' '$T/state/auto-deploy.log' && grep -q duration_s '$T/state/auto-deploy.log'"
assert "красный C не выбран" bash -c "! grep -q $C '$T/calls'"

MIG="apps/crm/backend/alembic/versions/0100_x.py"
new_case day-no-migrations-active; FX_ACTIVITY=7; tick "$DAY"
check "днём люди работают, миграций нет: сразу" deploy-now-no-migrations ok; expect_calls "без активности, без ожидания, без баннера" "ghcr $B;fetch $B;deploy $B"
assert "баннера не было" test ! -e "$T/banner_during_wait"
new_case night-no-migrations-active; FX_ACTIVITY=7; tick "$NIGHT"
check "ночью, миграций нет: сразу" deploy-now-no-migrations ok

new_case day-migrations-quiet; FX_FILES="docs/README.md $MIG"; tick "$DAY"
check "миграции есть, никого нет: сразу" deploy-now ok; expect_calls "активность прочитана, баннера нет" "ghcr $B;activity;fetch $B;deploy $B"
assert "баннера не было" test ! -e "$T/banner_during_wait"

new_case day-migrations-active; FX_FILES="docs/README.md $MIG"; FX_ACTIVITY=7
tick "$DAY"
check "миграции, люди работают: баннер 3 минуты и выкладка по сроку" banner-3m ok
assert "порядок вызовов: ожидание перед выкладкой" bash -c "paste -sd';' '$T/calls' | grep -Eq '^ghcr $B;activity;fetch $B;wait-until \\+(1[89][0-9]|2[0-3][0-9]);deploy $B\$'"
assert "баннер стоял во время ожидания: 3 минуты, planned" bash -c "grep -q '\"minutes\":3,\"kind\":\"planned\"' '$T/banner_during_wait'"
assert "баннер снят после выкладки" test ! -e "$T/maint/maintenance.json"
assert "метка своего баннера снята" test ! -e "$T/state/auto-deploy.banner"
assert "срок баннера не раньше чем через 3 минуты" python3 -I - "$T/banner_during_wait" "$DAY" <<'PY'
import datetime, json, sys
d = json.load(open(sys.argv[1])); now = int(sys.argv[2])
s = int(datetime.datetime.fromisoformat(d["starts_at"]).timestamp())
assert 180 <= s - now <= 240, s - now
PY

new_case day-migrations-active-night; FX_FILES="$MIG"; FX_ACTIVITY=3; tick "$NIGHT"
check "ночного режима нет: ночью люди работают - тоже баннер" banner-3m ok

# разницу определить не удалось - как с миграциями (безопасная сторона)
new_case diff-no-files; FX_NO_FILES=1; FX_ACTIVITY=5; tick "$DAY"
check "нет списка файлов - считаем, что миграции есть" banner-3m ok
new_case diff-no-files-quiet; FX_NO_FILES=1; tick "$DAY"
check "нет списка файлов, тихо" deploy-now ok
files_n() { for i in $(seq 1 "$1"); do printf 'docs/f%s.md ' "$i"; done; }
new_case diff-150-clean; FX_FILES="$(files_n 150)"; FX_ACTIVITY=5; tick "$DAY"
check "150 файлов без миграций" deploy-now-no-migrations ok
assert "один запрос compare" test "$(wc -l < "$T/compare_calls")" = 1
new_case diff-299-clean; FX_FILES="$(files_n 299)"; FX_ACTIVITY=5; tick "$DAY"
check "299 файлов без миграций" deploy-now-no-migrations ok
new_case diff-299-with-migration; FX_FILES="$(files_n 298) $MIG"; FX_ACTIVITY=5; tick "$DAY"
check "299 файлов, миграция последняя" banner-3m ok
new_case diff-300; FX_FILES="$(files_n 300)"; FX_ACTIVITY=5; tick "$DAY"
check "300 файлов - GitHub мог обрезать, как с миграциями" banner-3m ok
assert "один запрос compare" test "$(wc -l < "$T/compare_calls")" = 1
new_case diff-369-migration-cut; FX_FILES="$(files_n 369) $MIG"; FX_ACTIVITY=5; tick "$DAY"
check "369 файлов, миграция за пределом обрезки" banner-3m ok
# зависимости с собственными миграциями: подъём Django (ERP), версии образов с базами (compose)
for dp in apps/erp/backend/requirements.txt apps/erp/backend/requirements-dev.txt infra/compose/prod.yml infra/compose/db.yml; do
  new_case "deps-$(basename "$dp")"; FX_FILES="docs/x.py $dp"; FX_ACTIVITY=5; tick "$DAY"
  check "зависимости $dp: миграции возможны" banner-3m ok
done
new_case deps-near-miss; FX_FILES="apps/crm/backend/requirements.txt apps/erp/backend/requirements.in infra/deploy/x.sh notes/infra/compose/x.txt"; FX_ACTIVITY=5; tick "$DAY"
check "похожие пути зависимостей не считаются" deploy-now-no-migrations ok
new_case diff-renamed-from-migration; FX_FILES="docs/x.py"; FX_FILES_RENAMED="apps/eds/alembic/versions/0001_a.py"; FX_ACTIVITY=5; tick "$DAY"
check "перенос файла из каталога миграций" banner-3m ok
new_case diff-first-deploy; rm -f "$T/state/current_tag"; FX_ACTIVITY=5; tick "$DAY"
check "первая выкладка - разницы нет, считаем, что миграции есть" banner-3m ok
for mp in apps/crm/backend/alembic/versions/a.py apps/eds/alembic/versions/a.py apps/erp/backend/sales/migrations/0009_a.py packages/rt-bus/rt_bus/django/migrations/0002_a.py; do
  new_case "mig-path-$(basename "$(dirname "$mp")")-$(basename "$mp")"; FX_FILES="$mp"; FX_ACTIVITY=5; tick "$DAY"
  check "путь миграции $mp" banner-3m ok
done
new_case near-miss-paths; FX_FILES="apps/erp/backend/notes/migrations-howto.txt apps/crm/backend/app/versions.py"; FX_ACTIVITY=5; tick "$DAY"
check "похожие, но не миграции" deploy-now-no-migrations ok

# баннер, оставшийся от прежнего тика, не дожившего до выкладки: срок пришёл - выкладываем; срок впереди - ждём; окно прошло - решаем заново
new_case standing-banner-due; FX_FILES="$MIG"; FX_ACTIVITY=9; mkdir -p "$T/maint"
MAINTENANCE_NOW="@$DAY" MAINTENANCE_DIR="$T/maint" bash "$here/../../../scripts/maintenance-notice.sh" set 12:03 3 planned >/dev/null
tick "$DAY"; check "оставшийся баннер, срок в пределах допуска" deploy-due ok
assert "баннер снят после выкладки" test ! -e "$T/maint/maintenance.json"
new_case standing-banner-wait; FX_FILES="$MIG"; FX_ACTIVITY=9; mkdir -p "$T/maint"
MAINTENANCE_NOW="@$DAY" MAINTENANCE_DIR="$T/maint" bash "$here/../../../scripts/maintenance-notice.sh" set 12:30 3 planned >/dev/null
tick "$DAY"; check "оставшийся баннер, срок далеко" wait-banner idle; expect_calls "без выкладки" "ghcr $B"
new_case standing-banner-no-migrations; FX_ACTIVITY=9; mkdir -p "$T/maint"; : > "$T/state/auto-deploy.banner"
MAINTENANCE_NOW="@$DAY" MAINTENANCE_DIR="$T/maint" bash "$here/../../../scripts/maintenance-notice.sh" set 12:30 3 planned >/dev/null
tick "$DAY"; check "свой оставшийся баннер, миграций нет: сразу" deploy-now-no-migrations ok

# чужой (ручной) баннер: тик его не стирает и до срока не выкладывает, даже без миграций; срок пришёл - выкладывает
new_case foreign-banner-no-migrations; FX_ACTIVITY=9; mkdir -p "$T/maint"
MAINTENANCE_NOW="@$DAY" MAINTENANCE_DIR="$T/maint" bash "$here/../../../scripts/maintenance-notice.sh" set 12:30 5 urgent >/dev/null
tick "$DAY"; check "чужой баннер, срок далеко, миграций нет" wait-banner idle; expect_calls "без выкладки" "ghcr $B"
assert "чужой баннер на месте" grep -q '"kind":"urgent"' "$T/maint/maintenance.json"
tick $((DAY + 1800)); check "срок чужого баннера пришёл" deploy-due ok
new_case foreign-banner-migrations; FX_FILES="$MIG"; FX_ACTIVITY=9; mkdir -p "$T/maint"
MAINTENANCE_NOW="@$DAY" MAINTENANCE_DIR="$T/maint" bash "$here/../../../scripts/maintenance-notice.sh" set 12:30 5 urgent >/dev/null
tick "$DAY"; check "чужой баннер, миграции" wait-banner idle; expect_calls "без выкладки" "ghcr $B"

# скачивание релиза перед баннером занимает время: срок баннера считается от момента постановки, баннер остаётся сегодняшним и ~3 минуты
for fs in 120 200; do
  new_case "fetch-delay-$fs"; FX_FILES="$MIG"; FX_ACTIVITY=7; FX_FETCH_SECS=$fs; tick "$DAY"
  check "скачивание $fs с, миграции, люди работают" banner-3m ok
  assert "[$fs] срок баннера 3-4 минуты от момента постановки, сегодняшний" python3 -I - "$T/banner_during_wait" "$((DAY + fs))" <<'PY'
import datetime, json, sys
d = json.load(open(sys.argv[1])); t = int(sys.argv[2])
s = int(datetime.datetime.fromisoformat(d["starts_at"]).timestamp())
assert 180 <= s - t <= 240, s - t
PY
done

# тик убит (TERM) во время ожидания баннера: свой баннер снят, выкладки нет, журнал «interrupted»
new_case term-during-wait; FX_FILES="$MIG"; FX_ACTIVITY=7; FX_TERM_IN_WAIT=1; tick "$DAY"
check "TERM во время баннера" banner-3m interrupted; expect_calls "выкладки нет" "ghcr $B;activity;fetch $B;wait-until +180"
assert "свой баннер снят" test ! -e "$T/maint/maintenance.json"
assert "метка баннера снята" test ! -e "$T/state/auto-deploy.banner"
assert "current_tag прежний" test "$(cat "$T/state/current_tag")" = "$A"
new_case expired-banner; FX_FILES="$MIG"; FX_ACTIVITY=0; mkdir -p "$T/maint"
printf '{"starts_at":"2026-11-28T11:00:00+05:00","minutes":3,"kind":"planned"}\n' > "$T/maint/maintenance.json"; tick "$DAY"
check "окно баннера прошло, тихо" deploy-now ok

new_case day-activity-unknown; FX_FILES="$MIG"; FX_ACTIVITY=0; FX_ACTIVITY_RC=1; tick "$DAY"
check "активность не прочитана" activity-unknown idle; expect_calls "без выкладки" "ghcr $B;activity"

new_case images-incomplete; FX_IMAGES=1; tick "$NIGHT"
check "образы не готовы" wait-images idle; expect_calls "без выкладки" "ghcr $B"

new_case no-stand-ok; FX_STAND="$A"; tick "$NIGHT"
check "зелёный CI, но нет stand-ok" wait-stand "ждёт проверки на стенде"; expect_calls "ничего не выкладываем и образы не смотрим" ""
assert "status.json говорит про стенд" grep -q "ждёт проверки на стенде" "$T/state/auto-deploy.status.json"
assert "в журнале sha, ждущий стенда" grep -q "\"sha\":\"$B\"" "$T/state/auto-deploy.log"
FX_STAND="$B $A"; tick "$((NIGHT + 600))"
check "stand-ok поставлен - выкладываем" deploy-now-no-migrations ok

new_case newest-lacks-stand; FX_COMMITS="$C $B $A"; FX_GREEN="$C $B $A"; FX_STAND="$B $A"; tick "$NIGHT"
check "новейший без stand-ok пропускается, берётся новейший с обоими" deploy-now-no-migrations ok; expect_calls "выложен B" "ghcr $B;fetch $B;deploy $B"

new_case stand-ok-without-ci; FX_GREEN="$A"; FX_STAND="$B $A"; tick "$NIGHT"
check "stand-ok без зелёного CI не годится" up-to-date idle

# ---- только собственная цепочка main (first-parent), DEPLOY-PICK-1 ----
# случай 26.12: main = слияние ветки из 12 коммитов; у её головы зелёная «CI ok» от прогона PR и нет stand-ok; CI коммита слияния не закончен;
# прежний коммит main принят на стенде. Выкладывается он.
merged_branch() { # <число промежуточных коммитов>: FX_COMMITS и FX_PARENTS для «M2 = слияние (M1, голова ветки)»
  local mids prev c; mids="$(branch_commits "$1")"
  FX_COMMITS="$M2 $H $mids$M1 $A"; FX_PARENTS="$M2=$M1,$H $M1=$A"; prev="$H"
  for c in $mids; do FX_PARENTS+=" $prev=$c"; prev="$c"; done
  FX_PARENTS+=" $prev=$A"
}
new_case merged-branch-head-green; merged_branch 11; FX_GREEN="$H $M1 $A"; FX_STAND="$M1 $A"; tick "$NIGHT"
check "голова влитой ветки не мешает принятому коммиту main" deploy-now-no-migrations ok; expect_calls "выложен M1" "ghcr $M1;fetch $M1;deploy $M1"

new_case pr-head-with-stand-ok; merged_branch 0; FX_GREEN="$H $M2 $M1 $A"; FX_STAND="$H $A"; tick "$NIGHT"
check "голова PR с зелёной CI и stand-ok не выкладывается" wait-stand "ждёт проверки на стенде"; expect_calls "ничего не выкладываем" ""
assert "ждёт коммит main, не голову PR" grep -q "\"sha\":\"$M2\"" "$T/state/auto-deploy.log"
FX_STAND="$H $M1 $A"; tick "$((NIGHT + 600))"
check "принят коммит main - выкладывается он, не голова PR" deploy-now-no-migrations ok; expect_calls "выложен M1" "ghcr $M1;fetch $M1;deploy $M1"

new_case wait-stand-names-main; merged_branch 3; FX_GREEN="$H $M1 $A"; FX_STAND="$A"; tick "$NIGHT"
check "принятого новее выложенного нет" wait-stand "ждёт проверки на стенде"
assert "назван коммит main" grep -q "\"sha\":\"$M1\"" "$T/state/auto-deploy.log"

# коммиты влитой ветки не тратят лимит AD_SCAN_LIMIT; прежний коммит main за пределами первой страницы - берётся следующая
new_case long-branch-next-page; merged_branch 120; FX_GREEN="$M1 $A"; FX_STAND="$M1 $A"; tick "$NIGHT"
check "ветка длиннее страницы" deploy-now-no-migrations ok; expect_calls "выложен M1" "ghcr $M1;fetch $M1;deploy $M1"
assert "две страницы списка" test "$(wc -l < "$T/commit_calls")" = 2
new_case one-page; merged_branch 12; FX_GREEN="$M1 $A"; FX_STAND="$M1 $A"; tick "$NIGHT"
assert "обычный тик - один запрос списка" test "$(wc -l < "$T/commit_calls")" = 1
new_case branch-beyond-pages; merged_branch 320; FX_GREEN="$M1 $A"; FX_STAND="$M1 $A"; tick "$NIGHT"
check "дальше трёх страниц не ищем" no-green-main "idle; обход остановлен на пределе: страниц списка 3"; expect_calls "ничего не выкладываем" ""
assert "не больше трёх запросов списка" test "$(wc -l < "$T/commit_calls")" = 3
new_case next-page-fails; merged_branch 120; FX_GREEN="$M1 $A"; FX_STAND="$M1 $A"; FX_COMMITS_FAIL_PAGE=2; tick "$NIGHT"
check "сбой на второй странице - сбой API" api-unavailable idle; expect_calls "ничего не выкладываем" ""

# лимит незелёных считает только коммиты самого main: 8 красных подряд - дальше не ищем
new_case scan-limit; FX_COMMITS="$(branch_commits 8)$B $A"; FX_GREEN="$B $A"; FX_STAND="$B $A"; tick "$NIGHT"
check "8 незелёных коммитов main - предел тика" no-green-main "idle; обход остановлен на пределе: проверок «CI ok» 8"

new_case stand-revoked
out="$(AUTO_DEPLOY_REPO=acme/platform bash -c 'source "$1"; echo "[$2,$3]" | stand_ok' _ "$script" \
  "$(fake_status stand-ok success 2026-11-27T10:00:00Z acme)" "$(fake_status stand-ok failure 2026-11-27T11:00:00Z acme)")"
assert "снятый stand-ok (failure позже success) не годится" test "$out" = false

# снятие stand-ok во время ожидания срока баннера: выкладки нет, баннер снят
new_case revoked-during-banner-wait; FX_FILES="$MIG"; FX_ACTIVITY=7; FX_STAND_FLIP=2
tick "$DAY"
check "stand-ok снят, пока шёл баннер" stand-revoked "stand-ok снят"; expect_calls "выкладки нет" "ghcr $B;activity;fetch $B;wait-until +180"
assert "свой баннер снят" test ! -e "$T/maint/maintenance.json"

# пауза, поставленная во время ожидания срока баннера: выкладки нет, баннер снят
new_case paused-during-banner-wait; FX_FILES="$MIG"; FX_ACTIVITY=7; FX_PAUSE_IN_WAIT=1; tick "$DAY"
check "пауза во время баннера" banner-3m paused; expect_calls "выкладки нет" "ghcr $B;activity;fetch $B;wait-until +180"
assert "свой баннер снят" test ! -e "$T/maint/maintenance.json"
unset FX_PAUSE_IN_WAIT

new_case revoked-after-wait-images; FX_IMAGES=1; tick "$NIGHT"
check "образов ещё нет" wait-images idle
FX_IMAGES=0; FX_STAND="$A"; tick $((NIGHT + 600))
check "stand-ok снят, образы готовы" wait-stand "ждёт проверки на стенде"; expect_calls "выкладки нет" "ghcr $B"

new_case revoked-between-pick-and-deploy; FX_STAND_FLIP=1; tick "$NIGHT"   # statuses: 1-й вызов (выбор B) ок, перечитывание перед баннером уже видит снятие
check "снят перед баннером" stand-revoked "stand-ok снят"; expect_calls "выкладки нет" "ghcr $B"

new_case revoked-before-deploy; FX_STAND_FLIP=2; FX_COMMITS="$B $A"; tick "$NIGHT"   # выбор и перечитывание после образов - ок, перед выкладкой уже снят
check "снят после тарбола, перед выкладкой" stand-revoked "stand-ok снят"; expect_calls "тарбол был, deploy нет" "ghcr $B;fetch $B"
assert "current_tag прежний" test "$(cat "$T/state/current_tag")" = "$A"

# ---- отметка считается только от своего издателя ----
new_case foreign-check-run; FX_GREEN="$A"; FX_FOREIGN_GREEN="$B"; tick "$NIGHT"
check "«CI ok» другого приложения - как отсутствующая" up-to-date idle; expect_calls "ничего не выкладываем" ""
assert "зелёной не запомнена" test ! -e "$T/state/auto-deploy.cache/green.github-actions.$B"
new_case cache-without-issuer; FX_GREEN="$A"; mkdir -p "$T/state/auto-deploy.cache"; : > "$T/state/auto-deploy.cache/green.$B"; tick "$NIGHT"
check "отметка кэша без издателя не считается" up-to-date idle
new_case other-ci-app; FX_CI_APP=ci-two; export AD_CI_APP_SLUG=ci-two; tick "$NIGHT"
check "издатель «CI ok» задаётся AD_CI_APP_SLUG" deploy-now-no-migrations ok
unset AD_CI_APP_SLUG

new_case foreign-stand-ok; FX_STAND="$A"; FX_FOREIGN_STAND="$B"; tick "$NIGHT"
check "stand-ok постороннего - как отсутствующий" wait-stand "ждёт проверки на стенде"; expect_calls "ничего не выкладываем" ""
new_case foreign-revoke; FX_FOREIGN_REVOKE="$B"; tick "$NIGHT"
check "failure постороннего не снимает настоящий stand-ok" deploy-now-no-migrations ok; expect_calls "выложен B" "ghcr $B;fetch $B;deploy $B"
new_case own-revoke; FX_REVOKED="$B"; tick "$NIGHT"
check "настоящее снятие действует" wait-stand "ждёт проверки на стенде"; expect_calls "ничего не выкладываем" ""
new_case own-revoke-foreign-success; FX_REVOKED="$B"; FX_FOREIGN_STAND="$B"; tick "$NIGHT"
check "посторонний success не возвращает снятую отметку" wait-stand "ждёт проверки на стенде"
new_case login-case; FX_LOGIN=Acme; tick "$NIGHT"
check "регистр логина не важен" deploy-now-no-migrations ok
new_case login-list; FX_LOGIN=second; export AD_STAND_OK_LOGINS="first second"; tick "$NIGHT"
check "список логинов AD_STAND_OK_LOGINS" deploy-now-no-migrations ok
new_case owner-outside-list; export AD_STAND_OK_LOGINS="first second"; tick "$NIGHT"
check "заданный список заменяет владельца по умолчанию" wait-stand "ждёт проверки на стенде"
unset AD_STAND_OK_LOGINS

# ---- пределы обхода и ручная выкладка ветки ----
own_chain() { # <число коммитов main без stand-ok> <следующий за ними>: все зелёные, «CI ok» уже в кэше (предел проверок не мешает)
  local c; FX_COMMITS="$(branch_commits "$1")$2"; [[ "$2" == "$A" ]] || FX_COMMITS+=" $A"
  FX_GREEN="$FX_COMMITS"; mkdir -p "$T/state/auto-deploy.cache"
  for c in $FX_COMMITS; do : > "$T/state/auto-deploy.cache/green.github-actions.$c"; done
}
new_case chain-30th; own_chain 29 "$B"; FX_STAND="$B $A"; tick "$NIGHT"
check "30-й свой коммит ещё виден" deploy-now-no-migrations ok; expect_calls "выложен B" "ghcr $B;fetch $B;deploy $B"
new_case chain-31st; own_chain 30 "$B"; FX_STAND="$B $A"; tick "$NIGHT"
check "31-й свой коммит за пределом" wait-stand "ждёт проверки на стенде; обход остановлен на пределе: своих коммитов main 30"
expect_calls "ничего не выкладываем" ""
new_case chain-current-after-30; own_chain 30 "$A"; FX_STAND="$A"; tick "$NIGHT"
check "выложенный сразу за пределом - предела в журнале нет" wait-stand "ждёт проверки на стенде"

new_case empty-next-page; merged_branch 120; FX_GREEN="$M1 $A"; FX_STAND="$M1 $A"; FX_COMMITS_EMPTY_PAGE=2; tick "$NIGHT"
check "пустая вторая страница - конец списка, не сбой" no-green-main idle
assert "два запроса списка, отступления нет" test "$(wc -l < "$T/commit_calls")" = 2 -a ! -e "$T/state/auto-deploy.backoff"

new_case three-parents; FX_COMMITS="$M2 $H $C $M1 $A"; FX_PARENTS="$M2=$M1,$H,$C $H=$A $C=$A $M1=$A"; FX_GREEN="$H $C $M1 $A"; FX_STAND="$H $C $M1 $A"; tick "$NIGHT"
check "слияние с тремя родителями: идём по первому" deploy-now-no-migrations ok; expect_calls "выложен M1, не головы веток" "ghcr $M1;fetch $M1;deploy $M1"

# выложен вручную коммит ветки (H); его слияние M2 зелёное и ждёт стенда, принятый M1 старше
branch_deployed() { # <compare H...M1> <compare H...M2>
  merged_branch 0; echo "$H" > "$T/state/current_tag"; FX_GREEN="$M2 $M1 $A"; FX_STAND="$M1 $A"; FX_COMPARE_MAP="$H...$M1=$1 $H...$M2=$2"
}
for older in behind diverged; do
  new_case "branch-deployed-$older"; branch_deployed "$older" ahead; tick "$NIGHT"
  check "после ручной выкладки ветки: ждёт стенда ($older)" wait-stand "ждёт проверки на стенде"; expect_calls "ничего не выкладываем" ""
  assert "назван новый коммит main" grep -q "\"sha\":\"$M2\"" "$T/state/auto-deploy.log"
done
FX_STAND="$M2 $M1 $A"; tick "$((NIGHT + 600))"
check "приняли слияние - выкладывается" deploy-now-no-migrations ok
new_case branch-deployed-not-merged; branch_deployed behind diverged; tick "$NIGHT"
check "новый зелёный не содержит выложенный - прежнее решение" skip-older idle

new_case no-token; FX_NO_TOKEN=1; tick "$NIGHT"
check "без токена" no-token "нужен GITHUB_TOKEN в auto-deploy.env"; expect_calls "ничего не делаем" ""

new_case ghcr-down; FX_IMAGES=2; tick "$NIGHT"
check "GHCR недоступен" ghcr-unavailable idle

new_case failed-tag; echo "$B" > "$T/state/failed_tags"; tick "$NIGHT"
check "sha в failed_tags" skip-failed idle; expect_calls "без выкладки" ""

new_case older; FX_COMPARE=behind; tick "$NIGHT"
check "кандидат старше выложенного" skip-older idle
new_case diverged; FX_COMPARE=diverged; tick "$NIGHT"
check "расходящийся" skip-diverged idle

new_case api-down; FX_API_FAIL=1; tick "$NIGHT"
check "API недоступен" api-unavailable idle; expect_calls "ничего не делаем" ""
assert "отступление записано" test -s "$T/state/auto-deploy.backoff"
tick $((NIGHT + 60)); check "внутри отступления тик пустой" api-backoff idle
unset FX_API_FAIL
tick $((NIGHT + 7200)); check "после отступления API вернулся" deploy-now-no-migrations ok
assert "отступление снято" test ! -e "$T/state/auto-deploy.backoff"

new_case smoke-fail; FX_DEPLOY=smoke-fail; tick "$NIGHT"
check "smoke упал" deploy-now-no-migrations rolled-back; expect_calls "откат после переключения" "ghcr $B;fetch $B;deploy $B;rollback"
assert "sha в failed_tags" grep -qxF "$B" "$T/state/failed_tags"
assert "current_tag - прежний" test "$(cat "$T/state/current_tag")" = "$A"
tick $((NIGHT + 600)); check "откаченный sha больше не берётся" skip-failed idle

new_case door-journal; FX_DOOR=3; tick "$NIGHT"
assert "замер deploy.sh в строке журнала" test "$(field door_closed_s)" = 3
new_case door-journal-rollback; FX_DOOR=4; FX_DEPLOY=smoke-fail; tick "$NIGHT"
assert "выкладка и откат складываются" test "$(field door_closed_s)" = 8

new_case pre-switch-fail; FX_DEPLOY=pre-fail
tick "$NIGHT";          check "сбой до переключения, 1" deploy-now-no-migrations failed-before-switch
tick $((NIGHT + 600)); check "сбой до переключения, 2" deploy-now-no-migrations failed-before-switch
tick $((NIGHT + 1200)); check "сбой до переключения, 3" deploy-now-no-migrations gave-up
assert "после трёх попыток sha в failed_tags" grep -qxF "$B" "$T/state/failed_tags"
assert "откат не вызывался" bash -c "! grep -q rollback '$T/calls'"

new_case locked; ( exec 8>"$T/state/deploy.lock"; flock -n 8; tick "$NIGHT" )
check "замок занят" locked idle; expect_calls "без выкладки" ""

new_case paused; touch "$T/state/auto-deploy.paused"; tick "$NIGHT"
check "пауза" paused idle; expect_calls "без выкладки" ""
assert "status.json говорит paused" grep -q '"paused":true' "$T/state/auto-deploy.status.json"

new_case first-deploy; rm -f "$T/state/current_tag"; tick "$NIGHT"
check "первая выкладка без current_tag" deploy-now ok

new_case stale-banner; FX_COMMITS="$A"; mkdir -p "$T/maint"
printf '{"starts_at":"2026-11-28T09:00:00+05:00","minutes":20,"kind":"planned"}\n' > "$T/maint/maintenance.json"; tick "$DAY"
check "нечего выкладывать, старый баннер" up-to-date idle
assert "старый баннер снят" test ! -e "$T/maint/maintenance.json"

# настоящий banner_set (тик подменяет его в таблице выше): предупреждение на 3 минуты - текст баннера «работа прервётся на 2-3 минуты» верен
new_case real-banner-set
(
  export AD_NOW=$DAY AUTO_DEPLOY_ENV=/nonexistent
  # shellcheck source=infra/deploy/auto-deploy.sh
  source "$script"
  MAINTENANCE_NOW="@$DAY" banner_set 12:04
)
assert "настоящий banner_set пишет 3 минуты, planned" grep -q '"minutes":3,"kind":"planned"' "$T/maint/maintenance.json"

# журнал: каждая строка - JSON с нужными полями; ротация
new_case journal; tick "$NIGHT"
python3 -I - "$T/state/auto-deploy.log" <<'PY' || { echo "FAIL [journal] строка журнала не JSON"; fails=$((fails + 1)); }
import json, sys
for line in open(sys.argv[1]):
    d = json.loads(line)
    assert set(d) == {"ts", "sha", "decision", "result", "duration_s", "fetch", "door_closed_s"}, d
PY
head -c 600000 /dev/zero | tr '\0' 'x' > "$T/state/auto-deploy.log"; FX_COMMITS="$A"; tick "$NIGHT"
assert "журнал ротирован" test -f "$T/state/auto-deploy.log.1"

# реальный api_get: ETag-кэш (304 отдаёт тело из кэша) и отказ при 403
new_case etag
stub="$T/bin"; mkdir -p "$stub"
cat > "$stub/curl" <<'STUB'
#!/usr/bin/env bash
# стаб curl для api_get: запоминает, был ли If-None-Match, и отвечает по $STUB_MODE
hdr=""; out=""; while [ $# -gt 0 ]; do case "$1" in -D) hdr="$2"; shift ;; -o) out="$2"; shift ;; -H) case "$2" in If-None-Match*) echo "$2" >> "$STUB_LOG" ;; esac; shift ;; esac; shift; done
case "$STUB_MODE" in
  200) printf 'HTTP/2 200\r\netag: "abc"\r\n\r\n' > "$hdr"; echo '[{"sha":"x1"}]' > "$out"; printf 200 ;;
  304) printf 'HTTP/2 304\r\n\r\n' > "$hdr"; : > "$out"; printf 304 ;;
  403) printf 'HTTP/2 403\r\n\r\n' > "$hdr"; : > "$out"; printf 403 ;;
esac
STUB
chmod +x "$stub/curl"
(
  export PATH="$stub:$PATH" STUB_LOG="$T/ifnone" AD_NOW=$NIGHT
  # shellcheck source=infra/deploy/auto-deploy.sh
  source "$script"
  STUB_MODE=200 api_get "commits?sha=main" | grep -q x1 || { echo "FAIL [etag] 200"; exit 1; }
  STUB_MODE=304 api_get "commits?sha=main" | grep -q x1 || { echo "FAIL [etag] 304 не отдал кэш"; exit 1; }
  grep -q '"abc"' "$STUB_LOG" || { echo "FAIL [etag] If-None-Match не отправлен"; exit 1; }
  if STUB_MODE=403 api_get "commits?sha=other" >/dev/null 2>&1; then echo "FAIL [etag] 403 должен быть ошибкой"; exit 1; fi
) || fails=$((fails + 1))

# ---- fetch_release: скачиваются только нужные пути (DEPLOY-FETCH-SLIM); сеть подменена заглушкой curl на python3 ----
fx="$root_tmp/fetch"; mkdir -p "$fx/bin"
cat > "$fx/bin/curl" <<'STUB'
#!/usr/bin/env python3
import sys, os, json, hashlib, re, io, tarfile
a = sys.argv[1:]; urls = []; out = None; cfg = None; i = 0
while i < len(a):
    x = a[i]
    if x in ("--max-time", "--retry", "-H", "-D", "-w"): i += 1
    elif x == "-o": out = a[i + 1]; i += 1
    elif x == "-K": cfg = a[i + 1]; i += 1
    elif x.startswith("http"): urls.append(x)
    i += 1
pairs = [(u, out) for u in urls]
if cfg:
    t = open(cfg).read()
    pairs += list(zip(re.findall(r'url = "([^"]+)"', t), re.findall(r'output = "([^"]+)"', t)))
files = json.load(open(os.environ["FX_DIR"] + "/files.json"))   # путь -> [режим, содержимое]
sha = os.environ["FX_SHA"]; tsha = "7" * 40
def bsha(c): b = c.encode(); return hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()
log = open(os.environ["FX_DIR"] + "/urls", "a")
for u, o in pairs:
    log.write(u + "\n")
    if os.environ.get("FX_FAIL_ALL") or (os.environ.get("FX_RAW_FAIL") and "raw.githubusercontent" in u): sys.exit(22)
    if "/git/commits/" in u:
        body = json.dumps({"sha": os.environ.get("FX_COMMIT_REPLY", sha), "tree": {"sha": tsha}})
    elif "/git/trees/" in u:
        body = json.dumps({"truncated": bool(os.environ.get("FX_TRUNC")), "tree": [
            {"path": p, "type": "blob", "mode": m, "sha": bsha(c)} for p, (m, c) in files.items()]
            + [{"path": d, "type": "tree", "mode": "040000", "sha": "9" * 40} for d in ("infra", "infra/deploy", "apps", "apps/crm/infra", "docs")]
            + ([{"path": "infra/sub", "type": "commit", "mode": "160000", "sha": "8" * 40}] if os.environ.get("FX_SUBMODULE") else [])
            + ([{"path": "infra/link", "type": "blob", "mode": "120000", "sha": "8" * 40}] if os.environ.get("FX_SYMLINK") else [])})
    elif "raw.githubusercontent" in u:
        p = u.split("/" + sha + "/", 1)[1]; c = files[p][1]
        if os.environ.get("FX_CORRUPT") and p.endswith("deploy.sh"): c += "x"
        body = c
    elif "/tarball/" in u:
        bio = io.BytesIO()
        with tarfile.open(fileobj=bio, mode="w:gz") as tf:
            top = os.environ.get("FX_TAR_TOP", "owner-repo-" + sha[:7])
            for p, (m, c) in files.items():
                ti = tarfile.TarInfo(top + "/" + p); ti.size = len(c.encode()); ti.mode = int(m[-3:], 8)
                tf.addfile(ti, io.BytesIO(c.encode()))
        body = bio.getvalue()
    else: sys.exit(22)
    os.makedirs(os.path.dirname(o), exist_ok=True)
    open(o, "wb").write(body if isinstance(body, bytes) else body.encode())
STUB
chmod +x "$fx/bin/curl"
python3 -I - "$fx/files.json" <<'PY'
import json, sys
json.dump({
  "infra/deploy/deploy.sh": ["100755", "echo deploy\n"], "infra/compose/a.yml": ["100644", "x: 1\n"],
  "apps/crm/infra/casbin/model.conf": ["100644", "m\n"], "packages/contracts/mcp-tools.json": ["100644", "{}\n"],
  "scripts/maintenance-notice.sh": ["100755", "echo n\n"],
  "docs/screens/big.png": ["100644", "PNG"], "apps/crm/backend/app.py": ["100644", "print()\n"], "infra-other/x": ["100644", "y"],
}, open(sys.argv[1], "w"))
PY
fetch_case() { # <имя>; дальше env FX_* ; результат: rc в $FRC, stderr в $FERR, release в $FREL
  export FX_DIR="$fx" FX_SHA="$B" RT_RELEASES="$root_tmp/rel-$1"; rm -rf "$RT_RELEASES"; : > "$fx/urls"
  FREL="$RT_RELEASES/$B"
  (
    export PATH="$fx/bin:$PATH" AD_NOW=$NIGHT RT_STATE="$root_tmp/st-$1" RT_ROOT="$root_tmp" GITHUB_TOKEN=t AUTO_DEPLOY_REPO=o/r
    mkdir -p "$RT_STATE"
    # shellcheck source=infra/deploy/auto-deploy.sh
    source "$script"
    fetch_release "$B" 2>"$fx/err"; rc=$?; echo "$AD_FETCH" > "$fx/mode"; exit $rc
  ); FRC=$?; FERR="$(cat "$fx/err")"
}
fassert() { if ! "${@:2}"; then echo "FAIL [fetch] $1"; fails=$((fails + 1)); fi; }
unset FX_SUBMODULE FX_SYMLINK FX_FAIL_ALL FX_RAW_FAIL FX_CORRUPT FX_TRUNC FX_COMMIT_REPLY FX_TAR_TOP
fetch_case ok
fassert "успех, режим slim" test "$FRC" = 0 -a "$(cat "$fx/mode")" = slim
fassert "нужные пути на месте" test -f "$FREL/infra/deploy/deploy.sh" -a -f "$FREL/infra/compose/a.yml" -a -f "$FREL/apps/crm/infra/casbin/model.conf" -a -f "$FREL/packages/contracts/mcp-tools.json" -a -f "$FREL/scripts/maintenance-notice.sh"
fassert "лишнего нет (docs, backend, infra-other)" test ! -e "$FREL/docs" -a ! -e "$FREL/apps/crm/backend" -a ! -e "$FREL/infra-other"
fassert "права исполнения по режиму blob" test -x "$FREL/infra/deploy/deploy.sh" -a ! -x "$FREL/infra/compose/a.yml"
fassert "сырых запросов ровно по нужным файлам (5), тарбола нет" bash -c "[ \$(grep -c raw.githubusercontent '$fx/urls') = 5 ] && ! grep -q tarball '$fx/urls' && ! grep -q 'big.png' '$fx/urls'"
fassert "временных каталогов не осталось" bash -c "[ -z \"\$(ls -A '$RT_RELEASES' | grep '^\\.fetch')\" ]"
# права не зависят от umask (на сервере 027): каталоги o+rx, файлы 644/755 по дереву (DEPLOY-FETCH-PERMS)
perm_ok() { # <каталог релиза>: нет каталога без 755 и файла вне 644/755
  [[ -z "$(find "$1" -type d ! -perm 755)" && -z "$(find "$1" -type f ! -perm 644 ! -perm 755)" \
    && "$(stat -c %a "$1/infra/deploy/deploy.sh")" = 755 && "$(stat -c %a "$1/apps/crm/infra/casbin/model.conf")" = 644 ]]
}
(umask 027; fetch_case umask-slim)
fassert "umask 027, slim: каталоги 755, файлы 644/755" bash -c "$(declare -f perm_ok); perm_ok '$FREL'"
(umask 027; FX_RAW_FAIL=1 fetch_case umask-tar)
fassert "umask 027, tarball: каталоги 755, файлы 644/755" bash -c "$(declare -f perm_ok); perm_ok '$FREL'"
# уже скачан - сеть не трогаем
: > "$fx/urls"; (export PATH="$fx/bin:$PATH" RT_RELEASES="$root_tmp/rel-ok" RT_STATE="$root_tmp/st-ok" RT_ROOT="$root_tmp" AD_NOW=$NIGHT; source "$script"; fetch_release "$B")
fassert "релиз уже скачан - запросов нет" test ! -s "$fx/urls"
# коммит в ответе не тот: отказ основного пути, откат на тарбол (тарбол проходит проверку каталога) с отметкой
FX_COMMIT_REPLY=$A fetch_case mismatch
fassert "несоответствие коммиту -> отметка и откат на tarball" test "$FRC" = 0 -a "$(cat "$fx/mode")" = tarball
fassert "в stderr причина и откат" bash -c "grep -q 'не соответствует' <<<'$FERR' && grep -q 'тарболом' <<<'$FERR'"
# и тарбол не тот коммит - полный отказ, каталог чист, релиза нет
FX_COMMIT_REPLY=$A FX_TAR_TOP=owner-repo-0000000 fetch_case mismatch2
fassert "оба пути не соответствуют коммиту -> отказ, релиза нет" test "$FRC" != 0 -a ! -e "$FREL"
fassert "после отказа временного каталога нет" bash -c "[ -z \"\$(ls -A '$RT_RELEASES' | grep '^\\.fetch')\" ]"
# содержимое не по хешу blob
FX_CORRUPT=1 fetch_case corrupt
fassert "подмена содержимого -> откат на tarball" test "$FRC" = 0 -a "$(cat "$fx/mode")" = tarball
# подмодуль или симлинк под infra/ - отказ основного пути
FX_SUBMODULE=1 fetch_case submod
fassert "подмодуль -> откат на tarball" test "$FRC" = 0 -a "$(cat "$fx/mode")" = tarball
FX_SYMLINK=1 fetch_case symlink
fassert "симлинк -> откат на tarball" test "$FRC" = 0 -a "$(cat "$fx/mode")" = tarball
# дерево обрезано
FX_TRUNC=1 fetch_case trunc
fassert "обрезанное дерево -> откат на tarball" test "$FRC" = 0 -a "$(cat "$fx/mode")" = tarball
# сбой скачивания файлов: откат работает
FX_RAW_FAIL=1 fetch_case rawfail
fassert "сбой файлов -> откат на tarball, release собран" test "$FRC" = 0 -a "$(cat "$fx/mode")" = tarball -a -f "$FREL/infra/deploy/deploy.sh"
# полный сбой сети: fetch-failed, временный каталог удалён, stderr с причиной
FX_FAIL_ALL=1 fetch_case dead
fassert "полный сбой -> код 1, релиза нет" test "$FRC" = 1 -a ! -e "$FREL"
fassert "сбой: временный каталог удалён" bash -c "[ -z \"\$(ls -A '$RT_RELEASES' | grep '^\\.fetch')\" ]"
fassert "сбой: причина в stderr" bash -c "grep -q 'tarball' <<<'$FERR'"
# в do_deploy сбой скачивания - fetch-failed и счётчик попыток (настоящая fetch_release, без подмены)
new_case fetchfail
(
  export PATH="$fx/bin:$PATH" AD_NOW=$DAY AUTO_DEPLOY_ENV=/nonexistent GITHUB_TOKEN=t FX_DIR="$fx" FX_SHA="$B" FX_FAIL_ALL=1
  # shellcheck source=infra/deploy/auto-deploy.sh
  source "$script"
  AD_T0=$AD_NOW; do_deploy "$B"; echo "$AD_RESULT" > "$T/res"; attempts_get "$B" > "$T/att"
) 2>/dev/null
fassert "do_deploy: fetch-failed и attempts=1" test "$(cat "$T/res")" = fetch-failed -a "$(cat "$T/att")" = 1

# pick-green-main.sh: то же правило издателя «CI ok» (настоящие git и jq, gh подменён)
pick="$root_tmp/pick"; mkdir -p "$pick/bin"
(
  cd "$pick" && git init -q repo && cd repo
  for n in one two; do git -c user.email=t@example.com -c user.name=t commit -q --allow-empty -m "$n"; done
  git update-ref refs/remotes/origin/main HEAD
)
cat > "$pick/bin/gh" <<'STUB'
#!/usr/bin/env bash
filter="${*: -1}"; sha="$(sed -n 's|.*/commits/\([0-9a-f]*\)/check-runs.*|\1|p' <<<"$*")"
app=github-actions; [[ "$sha" != "$PICK_FOREIGN" ]] || app=other-app
printf '{"check_runs":[{"app":{"slug":"%s"},"status":"completed","conclusion":"success","started_at":"2026-11-27T10:00:00Z"}]}' "$app" | jq -r "$filter"
STUB
chmod +x "$pick/bin/gh"
got="$(cd "$pick/repo" && PATH="$pick/bin:$PATH" GITHUB_REPOSITORY=acme/platform PICK_FOREIGN="$(git rev-parse HEAD)" bash "$here/../pick-green-main.sh" 2>/dev/null)"
if [[ "$got" != "$(git -C "$pick/repo" rev-parse HEAD~1)" ]]; then echo "FAIL [pick-green-main] выбран '$got', ожидали предыдущий коммит"; fails=$((fails + 1)); fi

if [[ "$fails" -ne 0 ]]; then echo "auto-deploy-test: провалов $fails"; exit 1; fi
echo "auto-deploy-test: ok"
