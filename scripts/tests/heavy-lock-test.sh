#!/usr/bin/env bash
# Тест scripts/heavy-lock.sh на временном каталоге слотов: два держателя, третий ждёт; повторный вход; CI=true и RT_HEAVY_LOCK=0;
# порядок прихода, билет умершего, убитого без родительского wait и остановленного ждущего, лёгкая полоса.
# Запуск: bash scripts/tests/heavy-lock-test.sh (входит в make deploy-check)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
lock="$here/../heavy-lock.sh"
tmp="$(mktemp -d)"
trap 'kill $(jobs -p) 2>/dev/null || true; kill -CONT $(jobs -p) 2>/dev/null || true; rm -rf "$tmp"' EXIT
export RT_HEAVY_LOCK_DIR="$tmp/slots" RT_HEAVY_SLEEP=0.2
unset RT_HEAVY_LOCK_HELD CI RT_HEAVY_LOCK
fail() { echo "FAIL: $*"; exit 1; }
wait_file() { for _ in $(seq 100); do [[ -e "$1" ]] && return 0; sleep 0.1; done; fail "нет $1"; }

command -v flock >/dev/null || { echo "heavy-lock-test: пропуск (нет flock)"; exit 0; }

# два держателя занимают оба слота, пока нет файла release
for n in 1 2; do
  bash "$lock" bash -c "touch '$tmp/held$n'; while [ ! -e '$tmp/release' ]; do sleep 0.1; done" 2>/dev/null &
done
wait_file "$tmp/held1"; wait_file "$tmp/held2"

# третий ждёт
bash "$lock" touch "$tmp/third" 2>/dev/null &
third=$!
sleep 1
[[ ! -e "$tmp/third" ]] || fail "третий взял слот, пока заняты два"

# освободили: третий проходит
touch "$tmp/release"
wait_file "$tmp/third"
wait "$third"
wait

# повторный вход: внутри держателя вложенный вызов не ждёт, даже если оба слота заняты им самим
out="$(bash "$lock" bash -c "bash '$lock' bash -c 'bash \"$lock\" echo nested' " 2>/dev/null)"
[[ "$out" == nested ]] || fail "повторный вход: $out"
out="$(bash "$lock" bash -c 'echo $RT_HEAVY_LOCK_HELD' 2>/dev/null)"
[[ "$out" == 1 ]] || fail "RT_HEAVY_LOCK_HELD не выставлен: $out"

# source берёт слот на время жизни скрипта и освобождает по выходу
bash -c ". '$lock'; [ \"\$RT_HEAVY_LOCK_HELD\" = 1 ]" 2>/dev/null || fail "source"

# CI=true и RT_HEAVY_LOCK=0: слот не берётся (оба слота заняты, команда всё равно идёт сразу)
rm -f "$tmp/release" "$tmp/held1" "$tmp/held2"
for n in 1 2; do
  bash "$lock" bash -c "touch '$tmp/held$n'; while [ ! -e '$tmp/release' ]; do sleep 0.1; done" 2>/dev/null &
done
wait_file "$tmp/held1"; wait_file "$tmp/held2"
[[ "$(CI=true timeout 5 bash "$lock" echo ci)" == ci ]] || fail "CI=true должен быть no-op"
[[ "$(RT_HEAVY_LOCK=0 timeout 5 bash "$lock" echo off)" == off ]] || fail "RT_HEAVY_LOCK=0 должен быть no-op"
touch "$tmp/release"
wait

# внешний держатель (прежняя обёртка): слот взят через FD без RT_HEAVY_LOCK_HELD, вложенный вызов не ждёт даже при двух занятых слотах
mkdir -p "$tmp/slots"
( exec 8>"$tmp/slots/slot1.lock"; flock -n 8
  exec 9>"$tmp/slots/slot2.lock"; flock -n 9
  [[ "$(env -u RT_HEAVY_LOCK_HELD timeout 5 bash "$lock" echo inner 2>/dev/null)" == inner ]] ) || fail "внешний держатель с открытым FD: вложенный вызов ждёт"

# каталог слотов недоступен на запись: одно предупреждение и no-op (форма с командой и форма source под set -euo pipefail)
if [[ "$(id -u)" != 0 ]]; then
  mkdir -p "$tmp/ro" && chmod 555 "$tmp/ro"
  [[ "$(RT_HEAVY_LOCK_DIR="$tmp/ro" timeout 5 bash "$lock" echo ro 2>/dev/null)" == ro ]] || fail "каталог только для чтения: команда должна идти"
  warns="$(RT_HEAVY_LOCK_DIR="$tmp/ro" timeout 5 bash "$lock" true 2>&1 >/dev/null | wc -l)"
  [[ "$warns" == 1 ]] || fail "ожидалось одно предупреждение, получено $warns"
  RT_HEAVY_LOCK_DIR="$tmp/ro" timeout 5 bash -c "set -euo pipefail; . '$lock'; true" 2>/dev/null || fail "source под set -e в каталоге только для чтения"
  chmod 755 "$tmp/ro"
fi
# после взятия слота stderr команды доходит до вызывающего (регрессия: exec ... 2>/dev/null глушил stderr навсегда)
[[ "$(RT_HEAVY_LOCK_DIR="$tmp/err" bash "$lock" bash -c 'echo e >&2' 2>&1 >/dev/null | grep -c '^e$')" == 1 ]] || fail "stderr команды под замком потерян"
[[ "$(RT_HEAVY_LOCK_DIR="$tmp/err" bash -c "set -euo pipefail; . '$lock'; readlink /proc/\$\$/fd/2" 2>&1 | tail -1)" != /dev/null ]] || fail "source-форма: stderr скрипта ушёл в /dev/null"

# порядок прихода: один слот занят; первым пришёл медленный (опрос раз в 1 с), вторым — быстрый (раз в 0,05 с).
# Без очереди быстрый почти всегда забирал бы слот первым; с очередью первым идёт пришедший раньше.
ord="$tmp/order"; mkdir -p "$ord"
export RT_HEAVY_LOCK_DIR="$ord/slots" RT_HEAVY_SLOTS=1
bash "$lock" bash -c "touch '$ord/held'; while [ ! -e '$ord/release' ]; do sleep 0.05; done" 2>/dev/null &
wait_file "$ord/held"
RT_HEAVY_SLEEP=1 bash "$lock" bash -c "echo slow >> '$ord/log'; sleep 0.3" 2>/dev/null &
for _ in $(seq 50); do [[ -n "$(ls "$ord/slots/queue" 2>/dev/null)" ]] && break; sleep 0.1; done
RT_HEAVY_SLEEP=0.05 bash "$lock" bash -c "echo fast >> '$ord/log'" 2>"$ord/fast.err" &
for _ in $(seq 50); do [[ "$(ls "$ord/slots/queue" 2>/dev/null | wc -l)" == 2 ]] && break; sleep 0.1; done
[[ "$(ls "$ord/slots/queue" | wc -l)" == 2 ]] || fail "ожидалось два билета ожидания"
sleep 0.5
touch "$ord/release"
wait
[[ "$(tr '\n' ' ' <"$ord/log")" == "slow fast " ]] || fail "порядок прихода нарушен: $(tr '\n' ' ' <"$ord/log")"
[[ "$(grep -c 'жду по очереди' "$ord/fast.err")" == 1 ]] || fail "ждущий должен один раз сказать, что ждёт"
[[ -z "$(ls "$ord/slots/queue")" ]] || fail "билеты не убраны после взятия слота: $(ls "$ord/slots/queue")"

# билет умершего: ждущий убит, не дождавшись, плюс билет несуществующего процесса — следующий не стоит за ними вечно
rm -f "$ord/release" "$ord/held" "$ord/log"
bash "$lock" bash -c "touch '$ord/held'; while [ ! -e '$ord/release' ]; do sleep 0.05; done" 2>/dev/null &
wait_file "$ord/held"
: >"$ord/slots/queue/0000000000000000001-999999999-1"
RT_HEAVY_SLEEP=5 bash "$lock" true 2>/dev/null &
dead=$!
for _ in $(seq 50); do [[ "$(ls "$ord/slots/queue" | wc -l)" == 2 ]] && break; sleep 0.1; done
kill -9 "$dead"; wait "$dead" 2>/dev/null || true
RT_HEAVY_SLEEP=0.05 timeout 10 bash "$lock" bash -c "echo alive >> '$ord/log'" 2>/dev/null &
sleep 0.3
touch "$ord/release"
wait
[[ "$(cat "$ord/log" 2>/dev/null)" == alive ]] || fail "ждущий застрял за билетом умершего процесса"
[[ -z "$(ls "$ord/slots/queue")" ]] || fail "билеты умерших не убраны: $(ls "$ord/slots/queue")"

state_of() { local st; st="$(cat "/proc/$1/stat" 2>/dev/null)" || return 0; st="${st##*) }"; printf '%s' "${st%% *}"; }
wait_state() { for _ in $(seq 50); do [[ "$(state_of "$1")" == "$2" ]] && return 0; sleep 0.1; done; fail "процесс $1 не в состоянии $2: $(state_of "$1")"; }

# ждущий убит, а родитель его не забрал (состояние Z): время старта в /proc ещё совпадает, но билет мёртвый
rm -f "$ord/release" "$ord/held" "$ord/log"
bash "$lock" bash -c "touch '$ord/held'; while [ ! -e '$ord/release' ]; do sleep 0.05; done" 2>/dev/null &
wait_file "$ord/held"
# родитель после запуска ждущего заменяет себя на sleep и детей не забирает
bash -c "RT_HEAVY_SLEEP=5 bash '$lock' true 2>/dev/null & echo \$! > '$ord/zpid'; exec sleep 60" &
parent=$!
wait_file "$ord/zpid"
for _ in $(seq 50); do [[ "$(ls "$ord/slots/queue" | wc -l)" == 1 ]] && break; sleep 0.1; done
kill -9 "$(cat "$ord/zpid")"
wait_state "$(cat "$ord/zpid")" Z
RT_HEAVY_SLEEP=0.05 timeout 10 bash "$lock" bash -c "echo alive >> '$ord/log'" 2>/dev/null &
alive=$!
sleep 0.3
touch "$ord/release"
wait "$alive" || fail "ждущий застрял за билетом убитого процесса, которого не забрал родитель"
[[ "$(cat "$ord/log" 2>/dev/null)" == alive ]] || fail "ждущий за убитым не выполнил команду"
[[ -z "$(ls "$ord/slots/queue")" ]] || fail "билет убитого не убран: $(ls "$ord/slots/queue")"
kill "$parent" 2>/dev/null || true
wait

# остановленный ждущий (Ctrl-Z, отладчик) очередь не держит, а его билет остаётся: продолжит — возьмёт слот
rm -f "$ord/release" "$ord/held" "$ord/log"
bash "$lock" bash -c "touch '$ord/held'; while [ ! -e '$ord/release' ]; do sleep 0.05; done" 2>/dev/null &
wait_file "$ord/held"
RT_HEAVY_SLEEP=0.2 bash "$lock" bash -c "echo resumed >> '$ord/log'" 2>/dev/null &
stopped=$!
for _ in $(seq 50); do [[ "$(ls "$ord/slots/queue" | wc -l)" == 1 ]] && break; sleep 0.1; done
kill -STOP "$stopped"
wait_state "$stopped" T
RT_HEAVY_SLEEP=0.05 timeout 10 bash "$lock" bash -c "echo alive >> '$ord/log'" 2>"$ord/alive.err" &
alive=$!
sleep 0.3
touch "$ord/release"
wait "$alive" || fail "ждущий застрял за остановленным процессом"
[[ "$(cat "$ord/log" 2>/dev/null)" == alive ]] || fail "ждущий за остановленным не выполнил команду"
[[ "$(ls "$ord/slots/queue" | wc -l)" == 1 ]] || fail "билет остановленного должен остаться: $(ls "$ord/slots/queue")"
kill -CONT "$stopped"
wait "$stopped" || fail "остановленный ждущий после продолжения не взял слот"
[[ "$(tr '\n' ' ' <"$ord/log")" == "alive resumed " ]] || fail "после продолжения: $(tr '\n' ' ' <"$ord/log")"
[[ -z "$(ls "$ord/slots/queue")" ]] || fail "билеты не убраны: $(ls "$ord/slots/queue")"
wait

# ждущий называет, кто впереди
rm -f "$ord/release" "$ord/held" "$ord/log"
bash "$lock" bash -c "touch '$ord/held'; while [ ! -e '$ord/release' ]; do sleep 0.05; done" 2>/dev/null &
wait_file "$ord/held"
RT_HEAVY_SLEEP=0.2 bash "$lock" true 2>/dev/null &
first=$!
for _ in $(seq 50); do [[ "$(ls "$ord/slots/queue" | wc -l)" == 1 ]] && break; sleep 0.1; done
RT_HEAVY_SLEEP=0.05 bash "$lock" true 2>"$ord/second.err" &
for _ in $(seq 50); do grep -q 'жду по очереди' "$ord/second.err" 2>/dev/null && break; sleep 0.1; done
grep -q "впереди процесс $first" "$ord/second.err" || fail "ждущий не назвал, кто впереди: $(cat "$ord/second.err")"
touch "$ord/release"
wait
unset RT_HEAVY_SLOTS

# лёгкая полоса: оба тяжёлых слота заняты — лёгкий прогон идёт сразу; в полосе три места, четвёртый ждёт
lane="$tmp/lane"; mkdir -p "$lane"
export RT_HEAVY_LOCK_DIR="$lane/slots"
for n in 1 2; do
  bash "$lock" bash -c "touch '$lane/heavy$n'; while [ ! -e '$lane/release' ]; do sleep 0.05; done" 2>/dev/null &
done
wait_file "$lane/heavy1"; wait_file "$lane/heavy2"
for n in 1 2 3; do
  RT_HEAVY_LANE=light bash "$lock" bash -c "touch '$lane/light$n'; while [ ! -e '$lane/release' ]; do sleep 0.05; done" 2>/dev/null &
done
wait_file "$lane/light1"; wait_file "$lane/light2"; wait_file "$lane/light3"
RT_HEAVY_LANE=light RT_HEAVY_SLEEP=0.05 bash "$lock" touch "$lane/light4" 2>/dev/null &
bash "$lock" touch "$lane/heavy3" 2>/dev/null &
sleep 1
[[ ! -e "$lane/light4" ]] || fail "четвёртый лёгкий прошёл при трёх занятых местах полосы"
[[ ! -e "$lane/heavy3" ]] || fail "третий тяжёлый прошёл при двух занятых слотах (лёгкая полоса не должна их расширять)"
touch "$lane/release"
wait_file "$lane/light4"; wait_file "$lane/heavy3"
wait
export RT_HEAVY_LOCK_DIR="$tmp/slots"

# лёгкая полоса — только для набора из четырёх лёгких заданий: список в ci_local.sh не расширять молча
grep -q 'case "\$s" in contracts | gitleaks | tokens | infra) ;; \*) light_only=0 ;; esac' "$here/../ci_local.sh" \
  || fail "ci_local.sh: список лёгких заданий изменён — сначала замер и строка в DECISIONS"

# то же на деле: подставная общая очередь записывает заявку и полосу и дальше прогон не пускает (timeout — на случай, если
# ci_local.sh перестанет входить в очередь: настоящие задания тест запускать не должен)
stub="$tmp/stub"; mkdir -p "$stub/bin" "$stub/queue"
cat >"$stub/bin/heavy" <<'SH'
#!/usr/bin/env bash
echo "mem=$2 lane=${RT_HEAVY_LANE:-unset}"
SH
chmod +x "$stub/bin/heavy"
ci_local() { (unset RT_HEAVY_QUEUE RT_HEAVY_QUEUE_HELD HEAVY_OFF RT_HEAVY_MEM; HEAVY_QUEUE_DIR="$stub/queue" PATH="$stub/bin:$PATH" timeout 20 "$@" 2>/dev/null | tail -1); }
[[ "$(ci_local bash "$here/../ci_local.sh" contracts)" == "mem=3 lane=light" ]] || fail "contracts: $(ci_local bash "$here/../ci_local.sh" contracts)"
[[ "$(ci_local bash "$here/../ci_local.sh" contracts gitleaks tokens infra)" == "mem=3 lane=light" ]] || fail "лёгкий набор целиком не в лёгкой полосе"
[[ "$(ci_local env RT_HEAVY_LANE=light bash "$here/../ci_local.sh" contracts crm)" == "mem=10 lane=unset" ]] \
  || fail "набор с тяжёлым заданием попал в лёгкую полосу: $(ci_local env RT_HEAVY_LANE=light bash "$here/../ci_local.sh" contracts crm)"
[[ "$(ci_local env RT_HEAVY_LANE=light bash "$here/../ci_local.sh" erp)" == "mem=10 lane=unset" ]] || fail "тяжёлое задание попало в лёгкую полосу"

echo "heavy-lock-test: ok"
