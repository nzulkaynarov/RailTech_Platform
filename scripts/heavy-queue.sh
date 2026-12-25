#!/usr/bin/env bash
# Общая очередь тяжёлых прогонов машины (команда `heavy` в PATH; DECISIONS 2026-12-26): полный прогон, запущенный напрямую,
# сам встаёт в неё — правило «только через очередь» нельзя забыть или обойти второй командой в одной строке.
#
#   source scripts/heavy-queue.sh; rt_heavy_queue_enter <ГБ> "$0" "$@"   в начале скрипта полного прогона: перезапустить
#                                                                         себя через очередь с заявкой на память
#   scripts/heavy-queue.sh <ГБ> <команда…>                                то же для произвольной команды (цели make)
#
# Очередь не нужна и не берётся: CI=true, RT_HEAVY_QUEUE=0, HEAVY_OFF (выключатель самой очереди), команды `heavy` нет, либо
# этот процесс или его предок уже прошёл очередь (метка RT_HEAVY_QUEUE_HELD у детей; билет очереди на PID:
# <каталог>/<pid>.json) — вложенные прогоны второй раз не ждут. Запуск `heavy -- <команда>` руками тоже узнаётся по билету.
# Очередь пускает по одному и держит заявленное место; свой предел «до двух» (scripts/heavy-lock.sh) остаётся для малых
# запусков и для машин без общей очереди.

rt_heavy_queue_held() {
  local dir pid=$$ stat
  dir="${HEAVY_QUEUE_DIR:-${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/heavy-queue}"
  while [[ "$pid" =~ ^[0-9]+$ && "$pid" -gt 1 ]]; do
    [[ -e "$dir/$pid.json" ]] && return 0
    stat="$(cat "/proc/$pid/stat" 2>/dev/null)" || return 1
    stat="${stat##*) }"        # после «(имя процесса)»: состояние, затем PID родителя
    stat="${stat#* }"
    pid="${stat%% *}"
  done
  return 1
}

rt_heavy_queue_enter() {
  local mem="$1" cmd="$2"
  shift 2
  [[ "${CI:-}" == true || "${RT_HEAVY_QUEUE:-}" == 0 ]] && return 0
  # Метка в окружении: очередь могла запустить команду без билета (HEAVY_OFF, каталог очереди недоступен) — без метки
  # прогон вставал бы в неё снова и снова и до работы не доходил.
  [[ -n "${RT_HEAVY_QUEUE_HELD:-}" || -n "${HEAVY_OFF:-}" ]] && return 0
  command -v heavy >/dev/null 2>&1 || return 0
  rt_heavy_queue_held && return 0
  [[ "$cmd" != */* && -f "$cmd" ]] && cmd="$PWD/$cmd" # `bash ci_local.sh` из своей папки: очередь ищет имя без пути в PATH
  echo "[heavy] полный прогон встаёт в общую очередь машины (заявка ${mem} ГБ; состояние — heavy --status)" >&2
  RT_HEAVY_QUEUE_HELD=1 exec heavy --mem "$mem" -- "$cmd" "$@"
}

# rt_pytest_names_tests <каталог тестов> <аргументы pytest…>: 0 — аргументы называют часть набора (путь, `-k`, `::`) или это
# не прогон (`--collect-only`); 1 — полный набор. Значение флага через пробел (`-n 6`, `-p no:xdist`, `-m "not slow"`) путём
# не считается: путь — слово с `/`, с `.py` или имя, которое есть в каталоге тестов.
rt_pytest_names_tests() {
  local base="$1" a
  shift
  for a in "$@"; do
    case "$a" in
      -k | -k* | *::* | --collect-only | --co | --fixtures | --markers | --help | -h | --version) return 0 ;;
      -*) ;;
      */* | *.py) return 0 ;;
      *) [[ -e "$base/$a" ]] && return 0 ;;
    esac
  done
  return 1
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  [[ $# -ge 2 ]] || { echo "usage: heavy-queue.sh <GB> <command...>" >&2; exit 2; }
  mem="$1"
  shift
  rt_heavy_queue_enter "$mem" "$@"
  exec "$@"
fi
