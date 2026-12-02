#!/usr/bin/env bash
# Тест scripts/docker-hygiene.sh с подменным docker в PATH (журнал вызовов): уборка по метке и возрасту, интервал, замок
# против идущего прогона, CI=true / RT_HYGIENE=0 / вложенный вызов — без уборки.
# Запуск: bash scripts/tests/docker-hygiene-test.sh (входит в make deploy-check)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
hyg="$here/../docker-hygiene.sh"
tmp="$(mktemp -d)"
trap 'kill $(jobs -p) 2>/dev/null || true; rm -rf "$tmp"' EXIT
fail() { echo "FAIL: $*"; exit 1; }
wait_file() { for _ in $(seq 100); do [[ -e "$1" ]] && return 0; sleep 0.1; done; fail "нет $1"; }

command -v flock >/dev/null || { echo "docker-hygiene-test: пропуск (нет flock)"; exit 0; }
date -d '1 hour ago' +%s >/dev/null 2>&1 || { echo "docker-hygiene-test: пропуск (не GNU date)"; exit 0; }

# Подменный docker: пишет вызов в журнал; `ps` отдаёт старый (5 суток) и свежий (1 час) служебные контейнеры.
mkdir -p "$tmp/bin"
cat >"$tmp/bin/docker" <<EOF
#!/usr/bin/env bash
echo "\$*" >>"$tmp/calls"
if [[ "\$1" == ps ]]; then
  echo "old111 \$(date -d '5 days ago' '+%Y-%m-%d %H:%M:%S %z') +05"
  echo "new222 \$(date -d '1 hour ago' '+%Y-%m-%d %H:%M:%S %z') +05"
fi
EOF
chmod +x "$tmp/bin/docker"
export PATH="$tmp/bin:$PATH" RT_HYGIENE_DIR="$tmp/h"
unset RT_HYGIENE_HELD CI RT_HYGIENE

run() { rm -f "$tmp/calls"; bash -c "set -euo pipefail; . '$hyg'; [ \"\$RT_HYGIENE_HELD\" = 1 ] || exit 3"; }

# первый прогон: уборка — старый контейнер с томами, сети и образы только по меткам, свежий контейнер остаётся
run || fail "source под set -euo pipefail"
grep -qx 'rm -fv old111' "$tmp/calls" || fail "старый контейнер не удалён: $(cat "$tmp/calls")"
! grep -q 'new222' "$tmp/calls" || fail "удалён свежий контейнер"
grep -q '^image prune -a -f --filter label=rt.test.image=1 --filter until=48h$' "$tmp/calls" || fail "нет уборки образов по метке"
grep -q '^network prune -f --filter label=rt.test.service=1 ' "$tmp/calls" || fail "нет уборки сетей по метке"
! grep -qE '^(volume|system|builder) prune' "$tmp/calls" || fail "уборка вышла за метки"

# в пределах интервала уборки нет
run || fail "повторный source"
[[ ! -e "$tmp/calls" ]] || fail "уборка внутри интервала: $(cat "$tmp/calls")"

# интервал истёк, но идёт чужой прогон (держит общий замок): уборки нет, свой прогон стартует
bash -c ". '$hyg'; touch '$tmp/held'; while [ ! -e '$tmp/release' ]; do sleep 0.1; done" &
wait_file "$tmp/held"
echo 0 >"$tmp/h/last-reap"
rm -f "$tmp/calls"
timeout 10 bash -c "set -euo pipefail; . '$hyg'" || fail "прогон рядом с идущим ждёт или падает"
[[ ! -e "$tmp/calls" ]] || fail "уборка при идущем прогоне: $(cat "$tmp/calls")"
touch "$tmp/release"
wait

# прогон закончился — следующий старт убирает
run || fail "source после чужого прогона"
grep -q '^image prune' "$tmp/calls" || fail "уборка не пошла после освобождения замка"

# CI=true, RT_HYGIENE=0 и вложенный вызов: ни уборки, ни замка
echo 0 >"$tmp/h/last-reap"
for env in CI=true RT_HYGIENE=0 RT_HYGIENE_HELD=1; do
  rm -f "$tmp/calls"
  env "$env" bash -c "set -euo pipefail; . '$hyg'" || fail "$env: source упал"
  [[ ! -e "$tmp/calls" ]] || fail "$env: уборка пошла"
done

# каталог недоступен на запись: одно предупреждение, скрипт идёт дальше
if [[ "$(id -u)" != 0 ]]; then
  mkdir -p "$tmp/ro" && chmod 555 "$tmp/ro"
  warns="$(RT_HYGIENE_DIR="$tmp/ro/x" bash -c "set -euo pipefail; . '$hyg'; echo ok" 2>&1 >/dev/null | wc -l)"
  [[ "$warns" == 1 ]] || fail "ожидалось одно предупреждение, получено $warns"
  chmod 755 "$tmp/ro"
fi

echo "docker-hygiene-test: ok"
