#!/usr/bin/env bash
# Общий предел тяжёлых проверок на машине: не больше двух одновременно (владелец 2026-11-26, память ПК 21 ГБ).
# Два слота — файлы slot1.lock и slot2.lock, flock; та же семантика, что у прежней внешней обёртки heavy.sh.
#
#   scripts/heavy-lock.sh <команда…>     взять слот, выполнить команду (exec), слот освобождается с её завершением
#   source scripts/heavy-lock.sh         взять слот на всё время жизни текущего bash-скрипта (ci_local.sh, test_*_local.sh)
#
# Вложенные вызовы не берут второй слот (RT_HEAVY_LOCK_HELD=1 уходит в окружение детей). Без слота: CI=true,
# RT_HEAVY_LOCK=0 или нет flock (macOS). Настройки: RT_HEAVY_LOCK_DIR (по умолчанию /tmp/claude-<uid>/rt-heavy),
# RT_HEAVY_SLOTS (2), RT_HEAVY_SLEEP (15 с между кругами ожидания).
#
# Порядок (DECISIONS 2027-01-02): ждущие идут по очереди прихода — билет <время>-<pid>-<старт процесса> в <каталог>/queue;
# слот пробует взять только первый живой билет; билет умершего (и убитого, которого родитель ещё не забрал) убирает
# следующий, остановленного ждущего пропускают. Без порядка прогон мог ждать 40 минут, пока пришедшие позже проходили
# вперёд. Каталог билетов недоступен — прежнее поведение без порядка.
#
# Лёгкая полоса (DECISIONS 2027-01-02): RT_HEAVY_LANE=light — свои слоты в <каталог>/light, RT_HEAVY_LIGHT_SLOTS (3).
# Только для наборов ci_local.sh из contracts, gitleaks, tokens, infra: по памяти они лёгкие (до ~0,6 ГБ на прогон) и не
# занимают место тяжёлых проверок; по процессору — contracts около одного ядра, gitleaks в контейнере 1–2 ядра со
# всплесками выше. Полосу выставляет сам ci_local.sh; руками для других команд её не ставить.

# Время старта (поле 22 /proc/<pid>/stat) и состояние (поле 3) процесса одной строкой «старт состояние»; пусто — процесса нет.
# Время старта отличает живого владельца билета от нового процесса с тем же PID.
_rt_heavy_proc() {
  local stat fields
  stat="$(cat "/proc/$1/stat" 2>/dev/null)" || return 0
  stat="${stat##*) }"
  read -ra fields <<<"$stat"
  printf '%s %s' "${fields[19]:-}" "${fields[0]:-}"
}

_rt_heavy_born() {
  local proc
  proc="$(_rt_heavy_proc "$1")"
  printf '%s' "${proc%% *}"
}

# Первый ли наш билет среди тех, кто может идти. Билет умершего убирается: процесса нет, PID занял другой процесс или
# процесс убит, а родитель его ещё не забрал (Z, X). Остановленного (T, t — Ctrl-Z, отладчик) пропускаем, билет оставляем:
# продолжит — пойдёт по своему месту. Кто стоит впереди — в _rt_heavy_ahead, для сообщения ждущему.
_rt_heavy_is_head() {
  local qdir="$1" mine="$2" t name pid born proc
  _rt_heavy_ahead=""
  for t in "$qdir"/*; do
    [[ -e "$t" ]] || continue
    [[ "$t" == "$mine" ]] && return 0
    name="${t##*/}"
    pid="${name#*-}"
    born="${pid#*-}"
    pid="${pid%%-*}"
    proc="$(_rt_heavy_proc "$pid")"
    if [[ -n "$born" && "${proc%% *}" == "$born" ]]; then
      case "${proc##* }" in
        Z | X | x) ;;
        T | t) continue ;;
        *)
          _rt_heavy_ahead="$pid"
          return 1
          ;;
      esac
    fi
    rm -f "$t" 2>/dev/null || true
  done
  return 0
}

_rt_heavy_acquire() {
  [[ "${RT_HEAVY_LOCK_HELD:-}" == 1 || "${CI:-}" == true || "${RT_HEAVY_LOCK:-}" == 0 ]] && return 0
  command -v flock >/dev/null 2>&1 || return 0
  local dir="${RT_HEAVY_LOCK_DIR:-/tmp/claude-$(id -u)/rt-heavy}" slots="${RT_HEAVY_SLOTS:-2}" slot
  if [[ "${RT_HEAVY_LANE:-}" == light ]]; then
    dir="$dir/light"
    slots="${RT_HEAVY_LIGHT_SLOTS:-3}"
  fi
  if ! mkdir -p "$dir" 2>/dev/null || [[ ! -w "$dir" ]]; then
    echo "[heavy] каталог слотов $dir недоступен на запись — лимит не применяется" >&2
    return 0
  fi
  # Слот уже держит внешний процесс (прежняя обёртка heavy.sh не выставляет RT_HEAVY_LOCK_HELD, но дети наследуют её FD).
  local link
  for link in /proc/$$/fd/*; do
    [[ "$(readlink "$link" 2>/dev/null)" == "$dir"/slot*.lock ]] && { export RT_HEAVY_LOCK_HELD=1; return 0; }
  done
  # $BASHPID читается здесь, а не внутри $(…): там это был бы PID подстановки, и билет считался бы билетом умершего.
  local qdir="$dir/queue" ticket="" said=0 me="$BASHPID" born _rt_heavy_ahead=""
  born="$(_rt_heavy_born "$me")"
  if mkdir -p "$qdir" 2>/dev/null && [[ -w "$qdir" ]]; then
    ticket="$qdir/$(date +%s%N)-$me-$born"
    { : >"$ticket"; } 2>/dev/null || ticket=""
  fi
  while true; do
    if [[ -z "$ticket" ]] || _rt_heavy_is_head "$qdir" "$ticket"; then
      for ((slot = 1; slot <= slots; slot++)); do
        # 2>/dev/null — на составной команде: у голого exec он остался бы на stderr shell навсегда
        if ! { exec {RT_HEAVY_FD}>"$dir/slot$slot.lock"; } 2>/dev/null; then
          echo "[heavy] не открыть $dir/slot$slot.lock — лимит не применяется" >&2
          [[ -z "$ticket" ]] || rm -f "$ticket" 2>/dev/null || true
          return 0
        fi
        if flock -n "$RT_HEAVY_FD"; then
          [[ -z "$ticket" ]] || rm -f "$ticket" 2>/dev/null || true
          echo "[heavy] slot $slot${RT_HEAVY_LANE:+ ($RT_HEAVY_LANE)}" >&2
          export RT_HEAVY_LOCK_HELD=1
          return 0
        fi
        exec {RT_HEAVY_FD}>&-
      done
    fi
    if [[ "$said" == 0 ]]; then
      said=1
      echo "[heavy] слоты заняты — жду по очереди прихода${_rt_heavy_ahead:+ (впереди процесс $_rt_heavy_ahead)}" >&2
    fi
    sleep "${RT_HEAVY_SLEEP:-15}"
  done
}

_rt_heavy_acquire
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  [[ $# -gt 0 ]] || { echo "usage: heavy-lock.sh <command...>" >&2; exit 2; }
  exec "$@"
fi
