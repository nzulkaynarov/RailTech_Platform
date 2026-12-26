#!/usr/bin/env bash
# DEPLOY-DOOR-1: выкладка не закрывает 80/443 и сохраняет журналы уходящей версии. Сначала настоящий `docker compose config` (определение
# Caddy одинаково в двух каталогах релизов), затем настоящие deploy.sh и rollback.sh с подменёнными docker и curl. Запуск: bash этот-файл
set -uo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
tmp="$(mktemp -d)"; trap 'rm -rf "${tmp:?}"' EXIT
fails=0
CASE=""
fail() { echo "FAIL [$CASE] $*"; fails=$((fails + 1)); }
assert() { local what="$1"; shift; "$@" || fail "$what"; }

# ---------- 1. причина: определение Caddy не должно зависеть от каталога релиза ----------
CASE=config-hash
sed 's/CHANGE_ME/ci-only-value/' "$root/infra/.env.prod.example" > "$tmp/env.sample"
for r in r1 r2; do
  mkdir -p "$tmp/trees/$r"
  cp -a "$root/infra" "$tmp/trees/$r/infra"
  RT_IMAGE_TAG=same CADDY_CONFIG_DIR=/opt/rt/ops/caddy docker compose -f "$tmp/trees/$r/infra/compose/base.yml" \
    -f "$tmp/trees/$r/infra/compose/prod.yml" --env-file "$tmp/env.sample" config --hash caddy > "$tmp/$r.hash" || fail "compose config $r"
done
assert "хеш определения caddy одинаков в двух каталогах релиза" cmp -s "$tmp/r1.hash" "$tmp/r2.hash"

# ---------- 2. подмены docker и curl ----------
mkdir -p "$tmp/bin"
cat > "$tmp/bin/docker" <<'STUB'
#!/usr/bin/env bash
# compose-вызовы пишутся в $FX/calls без общих флагов; контейнер caddy - это id в $FX/caddy_id
if [[ "$1" != compose ]]; then
  [[ "$1" != logs ]] || cat "$FX/logs/${@: -1}" 2>/dev/null
  exit 0
fi
shift
while [[ "$1" == -f || "$1" == --env-file || "$1" == --profile ]]; do shift 2; done
echo "$*" >> "$FX/calls"
case "$*" in
  "config --services") printf '%s\n' crm-api crm-bot erp-backend cabinet-web eds-api eds-worker caddy platform-bff platform-web ;;
  run*"caddy validate"*) for a in "$@"; do if [[ "$a" == *:/tmp/Caddyfile.next:ro ]]; then ! grep -q INVALID "${a%%:*}" || exit 1; fi; done ;;
  "ps -q caddy") cat "$FX/caddy_id" 2>/dev/null ;;
  "ps -a --format"*) printf '%s\n' "caddy c1" "crm-api c2" "erp-backend c3" "langfuse-web c4" ;;
  "ps --format"*) if [[ " ${FX_UNHEALTHY:-} " == *" ${@: -1} "* ]]; then echo unhealthy; else echo healthy; fi ;;
  up*caddy) [[ -s "$FX/caddy_id" && -z "${FX_RECREATE:-}" ]] || echo "id-$RANDOM$RANDOM" > "$FX/caddy_id" ;;
  exec*"caddy reload"*) [[ -z "${FX_RELOAD_HANG:-}" ]] || exec sleep 20; exit "${FX_RELOAD_RC:-0}" ;;
esac
exit 0
STUB
cat > "$tmp/bin/curl" <<'STUB'
#!/usr/bin/env bash
[[ ! -e "$FX/door_shut" ]]
STUB
chmod +x "$tmp/bin/docker" "$tmp/bin/curl"

release() { # <тег> <содержимое Caddyfile> [old]: каталог релиза с настоящими скриптами; сеть, дамп и smoke - заглушки
  local r="$tmp/root/releases/$1" s
  mkdir -p "$r"; cp -a "$root/infra" "$r/infra"
  printf '%s\n' "$2" > "$r/infra/caddy/Caddyfile.prod"
  for s in make-env-prod cpu-baseline-check smoke; do printf '#!/usr/bin/env bash\n' > "$r/infra/deploy/$s.sh"; done
  # на время «дампа» вход закрыт, если тест так просит
  printf '#!/usr/bin/env bash\n[[ -z "${FX_DOOR_SHUT_S:-}" ]] || { touch "$FX/door_shut"; sleep "$FX_DOOR_SHUT_S"; rm "$FX/door_shut"; }\necho dump >> "$FX/calls"\n' > "$r/infra/deploy/predeploy-dump.sh"
  # релиз до DEPLOY-DOOR-1: Caddyfile монтируется из каталога релиза
  [[ "${3:-}" != old ]] || sed -i 's/CADDY_CONFIG_DIR/OLD_MOUNT/g' "$r/infra/compose/prod.yml"
}
world() { # <имя>: пустой сервер
  CASE="$1"; rm -rf "${tmp:?}/root" "${tmp:?}/fx"; mkdir -p "$tmp/root/state" "$tmp/fx/logs"
  export FX="$tmp/fx" RT_ROOT="$tmp/root"
  printf '%s\n' CRM_DOMAIN=crm.example.org ERP_DOMAIN=erp.example.org CABINET_DOMAIN=cab.example.org PLATFORM_DOMAIN=platform.example.org RT_PROFILES= > "$RT_ROOT/.env.prod"
  chmod 600 "$RT_ROOT/.env.prod"
  unset FX_UNHEALTHY FX_RECREATE FX_RELOAD_RC FX_RELOAD_HANG FX_DOOR_SHUT_S
}
run() { # <скрипт> <тег-релиза> [аргументы...]: rc в RC, вывод в $tmp/out; журнал вызовов - только этого запуска
  : > "$FX/calls"
  env PATH="$tmp/bin:$PATH" RT_DOOR_INTERVAL=0.1 RT_UPSTREAM_WAIT=3 bash "$RT_ROOT/releases/$2/infra/deploy/$1" "${@:3}" > "$tmp/out" 2>&1
  RC=$?
}
deploy() { run deploy.sh "$1" "$1"; }
line() { grep -nE -- "$1" "$FX/calls" | head -n1 | cut -d: -f1; }
before() { local a b; a="$(line "$1")"; b="$(line "$2")"; [[ -n "$a" && -n "$b" && "$a" -lt "$b" ]]; }
count() { grep -cE -- "$1" "$FX/calls"; }
applied() { cat "$RT_ROOT/ops/caddy/Caddyfile"; }

# ---------- 3. порядок выкладки ----------
world unchanged; release t1 v1; release t2 v1
deploy t1; assert "первая выкладка проходит ($(tail -n3 "$tmp/out"))" test "$RC" = 0
id="$(cat "$FX/caddy_id")"
assert "Caddyfile положен в постоянный каталог" test "$(applied)" = v1
deploy t2; assert "вторая выкладка проходит" test "$RC" = 0
assert "контейнер caddy тот же" test "$(cat "$FX/caddy_id")" = "$id"
assert "ни reload, ни restart, ни пересоздания" test "$(count 'caddy reload|restart|force-recreate|^(stop|rm) ')" = 0
assert "первый up - без caddy и Платформы" grep -qx 'up -d --remove-orphans crm-api crm-bot erp-backend cabinet-web eds-api eds-worker' "$FX/calls"
assert "caddy отдельным последним up" test "$(grep '^up ' "$FX/calls" | tail -n1)" = "up -d --no-deps caddy"
assert "апстримы проверены до caddy" before 'ps --format .* cabinet-web$' '^up -d --no-deps caddy$'
assert "Caddyfile проверен до дампа" before 'caddy validate' '^dump$'
assert "журналы сняты до первого up" before '^ps -a --format' '^up '
assert "замер записан: 0" test "$(cat "$RT_ROOT/state/door_closed_s")" = 0

world caddyfile-only; release t1 v1; release t2 v2; deploy t1; id="$(cat "$FX/caddy_id")"; deploy t2
assert "выкладка проходит" test "$RC" = 0
assert "validate, затем reload" before 'caddy validate' '^exec -T caddy caddy reload'
assert "контейнер не пересоздан" test "$(cat "$FX/caddy_id")" = "$id"
assert "новый файл на месте" test "$(applied)" = v2

world invalid; release t1 v1; release t2 'INVALID {'; deploy t1; deploy t2
assert "выкладка остановлена" test "$RC" != 0
assert "ничего не тронуто: нет дампа, миграций, up, reload" test "$(count '^dump$|^up |^run --rm --no-deps [a-z]+-|^exec ')" = 0
assert "прежний Caddyfile" test "$(applied)" = v1
assert "current_tag прежний" test "$(cat "$RT_ROOT/state/current_tag")" = t1

world definition-changed; release t1 v1; release t2 v2; deploy t1; id="$(cat "$FX/caddy_id")"; export FX_RECREATE=1; deploy t2
assert "выкладка проходит" test "$RC" = 0
assert "пересоздан" test "$(cat "$FX/caddy_id")" != "$id"
assert "после апстримов" before 'ps --format .* erp-backend$' '^up -d --no-deps caddy$'
assert "после пересоздания reload не нужен" test "$(count 'caddy reload')" = 0

world unhealthy-upstream; release t1 v1; release t2 v2; deploy t1; export FX_UNHEALTHY=erp-backend; deploy t2
assert "выкладка не проходит" test "$RC" != 0
assert "caddy не тронут" test "$(count '^up -d --no-deps caddy$|caddy reload')" = 0
assert "прежний Caddyfile" test "$(applied)" = v1

world reload-fails; release t1 v1; release t2 v2; deploy t1; export FX_RELOAD_RC=1; deploy t2
assert "выкладка не проходит" test "$RC" != 0
assert "прежний Caddyfile возвращён" test "$(applied)" = v1
unset FX_RELOAD_RC; deploy t2
assert "повтор делает reload" test "$(count 'caddy reload')" = 1

world reload-hangs; release t1 v1; release t2 v2; deploy t1; export FX_RELOAD_HANG=1 RT_RELOAD_TIMEOUT=1
s0=$SECONDS; deploy t2
assert "зависший reload не держит выкладку ($((SECONDS - s0)) с)" test $((SECONDS - s0)) -lt 15
assert "выкладка не проходит" test "$RC" != 0
assert "прежний Caddyfile возвращён" test "$(applied)" = v1
unset RT_RELOAD_TIMEOUT

world prev-survives-retry; release t1 v1; release t2 v2; deploy t1
# прошлая попытка умерла на последнем шаге: новый файл уже на месте, прежний - в .prev
printf 'v1\n' > "$RT_ROOT/ops/caddy/Caddyfile.prev"; printf 'v2\n' > "$RT_ROOT/ops/caddy/Caddyfile"; deploy t2
assert "повтор не теряет прежний файл" test "$(cat "$RT_ROOT/ops/caddy/Caddyfile.prev")" = v1

world rollback-invalid; release t1 v1; release t2 v2; deploy t1; deploy t2
echo 'INVALID {' > "$RT_ROOT/releases/t1/infra/caddy/Caddyfile.prod"; run rollback.sh t2 t1
assert "проверка Caddyfile не блокирует откат ($(tail -n3 "$tmp/out"))" test "$RC" = 0
assert "предупреждение в журнале отката" grep -q 'ВНИМАНИЕ: Caddyfile' "$tmp/out"
assert "current_tag - откаченный релиз" test "$(cat "$RT_ROOT/state/current_tag")" = t1

world ops-not-writable; release t1 v1; mkdir -p "$RT_ROOT/ops"; : > "$RT_ROOT/ops/caddy"   # каталог занять нельзя (и под root)
deploy t1
assert "выкладка остановлена" test "$RC" != 0
assert "сказано про каталог и права, а не про validate" grep -q 'недоступен для записи' "$tmp/out"
assert "сервисы не тронуты" test "$(count '^dump$|^up ')" = 0

world rollback-old-release; release t1 v1; release t0 v0 old; release t2 v2
deploy t1; deploy t2; export FX_RECREATE=1; run rollback.sh t2 t0
assert "откат на релиз со старым монтированием проходит ($(tail -n3 "$tmp/out"))" test "$RC" = 0
assert "caddy пересоздаётся последним" test "$(grep '^up ' "$FX/calls" | tail -n1)" = "up -d --no-deps caddy"
assert "постоянный файл не тронут" test "$(applied)" = v2
assert "журналы сняты до первого up" before '^ps -a --format' '^up '

# ---------- 4. замер входа ----------
world door-measured; release t1 v1; export FX_DOOR_SHUT_S=2; RT_DOOR_WARN_S=0; export RT_DOOR_WARN_S; deploy t1
assert "выкладка не падает из-за закрытого входа" test "$RC" = 0
s="$(cat "$RT_ROOT/state/door_closed_s" 2>/dev/null)"
assert "замерено 2-3 с (получено '$s')" test "${s:-0}" -ge 2 -a "${s:-0}" -le 3
assert "предупреждение в журнале выкладки" grep -q 'ВНИМАНИЕ: вход на 80/443 не отвечал' "$tmp/out"
unset RT_DOOR_WARN_S

# ---------- 5. журналы уходящей версии ----------
world logs; release t1 v1; release t2 v1
cat > "$FX/logs/c1" <<'LOG'
caddy access line without problems
LOG
cat > "$FX/logs/c2" <<'LOG'
INFO quiet line
ERROR send failed https://api.telegram.org/bot123456789:AAFakeFakeFakeFakeFakeFake_-x/sendMessage
  File "x.py", line 1
ERROR Authorization: Bearer abcdefghijklmnop key sk-abcdefghijklmnop dsn postgresql://app:hunter2@db/crm
ERROR login password=hunter3 for someone@example.org phone +998901234567 {"api_key": "hunter4"}
LOG
echo "ERROR prompt text" > "$FX/logs/c4"
deploy t1; deploy t2
dir="$(find "$RT_ROOT/state/logs" -mindepth 1 -maxdepth 1 -name '*-t1' | head -n1)"
assert "каталог назван уходящим тегом" test -n "$dir"
assert "caddy - весь журнал" bash -c "zcat '$dir/caddy.log.gz' | grep -q 'without problems'"
assert "приложение - ошибка и строки следом" bash -c "zcat '$dir/crm-api.log.gz' | grep -q 'File \"x.py\"'"
assert "приложение - без обычных строк до первой ошибки" bash -c "! zcat '$dir/crm-api.log.gz' | grep -q 'quiet line'"
assert "секреты и личные данные замаскированы" bash -c "! zcat '$dir/crm-api.log.gz' | grep -qE 'AAFake|abcdefghijklmnop|hunter|someone@|998901234567'"
assert "langfuse не сохраняется" test ! -e "$dir/langfuse-web.log.gz"
assert "права без доступа посторонним" test "$(stat -c %a "$dir")" = 750

# маскирование: каждая форма - секрет не должен остаться
CASE=mask
mask() { ( source "$root/infra/deploy/lib.sh"; mask_log <<<"$1" ); }
masked() { # <секрет> <строка>
  local out; out="$(mask "$2")"
  [[ "$out" != *"$1"* ]] || fail "не замаскировано: $out"
}
tg="$(printf 'A%.0s' {1..35})"
masked '123 45 67'          'ERROR call +998 90 123 45 67 failed'
masked '123-45-67'          'ERROR call +998 (90) 123-45-67 failed'
masked '998901234567'       'ERROR chat 998901234567 not found'
masked 'abcdefgh12345'      'ERROR authorization: bearer abcdefgh12345'
masked 'eyJzdWIiOiIxIn0'    'ERROR bad jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl rejected'
masked 'sess0000value'      'ERROR request sessionid=sess0000value; path=/'
masked 'csrf0000value'      'ERROR csrftoken=csrf0000value'
masked 'opaque0000value'    'ERROR Cookie: theme=dark; rt=opaque0000value'
masked 'opaque1111value'    'ERROR Set-Cookie: rt=opaque1111value; HttpOnly'
masked 'opaque2222value'    'ERROR headers {"Cookie":["rt=opaque2222value"]}'
masked 'key0000value'       'ERROR X-Api-Key: key0000value'
masked 'dj4ngo'             "ERROR SECRET_KEY='dj4ngo)&#x y' rejected"
masked 'key1111value'       'ERROR FILES_KEY=key1111value'
masked 'sec2222value'       'ERROR S3_CLIENT_SECRET="sec2222value"'
masked 'tok3333value'       'ERROR env BOT_TOKEN: tok3333value'
masked "$tg"                "ERROR token 123456789:$tg unauthorized"
masked 'magic0000value'     'ERROR GET /auth/magic/magic0000value 500'
masked 'doc0000value'       'ERROR GET https://cab.example.org/d/doc0000value?x=1'
masked '31234567890123'     'ERROR duplicate person 31234567890123'
keep='2026-12-26T10:11:12.123456789Z ERROR at +05:00 took 1798264179370 ms request 6f1c2a9e-0b1d-4c3e-9f10-123456789012 status 502'
assert "обычные числа и время не тронуты: $(mask "$keep")" test "$(mask "$keep")" = "$keep"

# ротация: по числу и по объёму, последнее сохранение остаётся всегда
world rotation; mkdir -p "$RT_ROOT/state/logs"
for i in 1 2 3 4 5; do mkdir "$RT_ROOT/state/logs/2026010${i}T000000Z-x"; head -c 600000 /dev/zero > "$RT_ROOT/state/logs/2026010${i}T000000Z-x/a"; done
prune() { ( export RT_LOG_KEEP="$1" RT_LOG_MAX_MB="$2"; source "$root/infra/deploy/lib.sh"; prune_saved_logs "$RT_ROOT/state/logs" ); }
left() { find "$RT_ROOT/state/logs" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort | paste -sd' '; }
prune 3 200; assert "остались три новейших" test "$(left)" = "20260103T000000Z-x 20260104T000000Z-x 20260105T000000Z-x"
prune 10 1; assert "предел объёма: один новейший" test "$(left)" = "20260105T000000Z-x"
prune 1 0; assert "последнее не удаляется" test "$(left)" = "20260105T000000Z-x"

if [[ "$fails" -ne 0 ]]; then echo "deploy-door-test: провалов $fails"; exit 1; fi
echo "deploy-door-test: ok"
