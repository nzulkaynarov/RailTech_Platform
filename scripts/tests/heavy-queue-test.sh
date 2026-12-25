#!/usr/bin/env bash
# Тест scripts/heavy-queue.sh с подставной командой heavy: прямой запуск встаёт в очередь; билет своего процесса или предка,
# CI=true и RT_HEAVY_QUEUE=0 — без очереди; без команды heavy — просто выполняется.
# Запуск: bash scripts/tests/heavy-queue-test.sh (входит в make deploy-check)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
queue="$here/../heavy-queue.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
unset CI RT_HEAVY_QUEUE
export HEAVY_QUEUE_DIR="$tmp/queue"
mkdir -p "$tmp/bin" "$HEAVY_QUEUE_DIR"
fail() { echo "FAIL: $*"; exit 1; }
[[ -d /proc/$$ ]] || { echo "heavy-queue-test: пропуск (нет /proc)"; exit 0; }

# подставная очередь: пишет заявку в журнал, кладёт билет на свой PID и заменяет себя командой — как настоящая
cat >"$tmp/bin/heavy" <<'SH'
#!/usr/bin/env bash
[[ "$1" == --mem ]] || exit 64
echo "mem=$2" >>"$HEAVY_QUEUE_DIR/calls"
shift 2
[[ "$1" == -- ]] && shift
touch "$HEAVY_QUEUE_DIR/$$.json"
exec "$@"
SH
chmod +x "$tmp/bin/heavy"
calls() { [[ -e "$HEAVY_QUEUE_DIR/calls" ]] && wc -l <"$HEAVY_QUEUE_DIR/calls" | tr -d ' ' || echo 0; }

# 1. прямой запуск — один вход в очередь с заявленной памятью, команда выполнена
out="$(PATH="$tmp/bin:$PATH" bash "$queue" 7 echo ran)"
[[ "$out" == ran ]] || fail "команда не выполнена: $out"
[[ "$(calls)" == 1 ]] || fail "ожидался один вход в очередь, их $(calls)"
grep -qx "mem=7" "$HEAVY_QUEUE_DIR/calls" || fail "заявка памяти не передана"

# 2. скрипт, который встаёт в очередь сам, после перезапуска второй раз не встаёт
cat >"$tmp/full.sh" <<SH
#!/usr/bin/env bash
. "$queue"
rt_heavy_queue_enter 9 "\$0" "\$@"
echo "full \$*"
SH
chmod +x "$tmp/full.sh"
out="$(PATH="$tmp/bin:$PATH" "$tmp/full.sh" a b 2>/dev/null)"
[[ "$out" == "full a b" ]] || fail "скрипт после очереди: $out"
[[ "$(calls)" == 2 ]] || fail "скрипт должен войти в очередь ровно один раз, входов всего $(calls)"

# 3. предок уже в очереди — вложенный прогон не ждёт
out="$(PATH="$tmp/bin:$PATH" heavy --mem 5 -- bash -c "bash '$queue' 7 echo nested")"
[[ "$out" == nested ]] || fail "вложенный прогон: $out"
[[ "$(calls)" == 3 ]] || fail "вложенный прогон встал в очередь второй раз, входов $(calls)"

# 4. CI=true и RT_HEAVY_QUEUE=0 — без очереди
[[ "$(CI=true PATH="$tmp/bin:$PATH" bash "$queue" 7 echo ci)" == ci ]] || fail "CI=true"
[[ "$(RT_HEAVY_QUEUE=0 PATH="$tmp/bin:$PATH" bash "$queue" 7 echo off)" == off ]] || fail "RT_HEAVY_QUEUE=0"
[[ "$(calls)" == 3 ]] || fail "CI или RT_HEAVY_QUEUE=0 вошли в очередь"

# 5. команды heavy нет — просто выполняется
nopath="$tmp/empty"
mkdir -p "$nopath"
for tool in bash cat id; do ln -s "$(command -v "$tool")" "$nopath/$tool"; done
[[ "$(PATH="$nopath" bash "$queue" 7 bash -c "echo plain")" == plain ]] || fail "без heavy"

echo "heavy-queue-test: OK"
