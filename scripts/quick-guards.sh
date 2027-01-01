#!/usr/bin/env bash
# Быстрые сторожа перед push: то, на чём CI краснеет чаще всего, но проверяется за секунды–минуты и только по
# изменённым файлам ветки (оформление, типы, литералы цвета, копия справки, узбекский алфавит, трейлеры коммитов,
# один лист миграций после слияния с базой, совместимость контракта). Не заменяет затронутые тесты задачи и не гоняет полные наборы — их гоняет CI.
# Запуск из корня worktree:  scripts/quick-guards.sh        (база — origin/main)
#                             BASE=origin/x scripts/quick-guards.sh
# Каждое замечание — строка «BLOCKER: …»; код выхода 1, если есть хоть одно.
set -uo pipefail
GUARDS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$(git rev-parse --show-toplevel)" || exit 1
BASE="${BASE:-origin/main}"
git fetch -q origin "${BASE#origin/}" 2>/dev/null || true
base=$(git merge-base HEAD "$BASE")
changed=$(git diff --name-only "$base"...HEAD; git diff --name-only; git diff --name-only --cached)
changed=$(printf '%s\n' "$changed" | sort -u | while read -r f; do [ -n "$f" ] && [ -e "$f" ] && echo "$f"; done)
blockers=0
say() { echo "BLOCKER: $*"; blockers=$((blockers + 1)); }
has() { grep -qE "$1" <<<"$changed"; }
pick() { printf '%s\n' "$changed" | grep -E "$1" || true; }
step() { echo "· $*"; }

behind=$(git rev-list --count HEAD.."$BASE")
[ "$behind" -gt 0 ] && echo "note: ветка отстаёт от $BASE на $behind коммитов — влейте его перед push"

# Трейлер каждого своего коммита.
for c in $(git rev-list --no-merges "$base"..HEAD); do
  grep -q '^Co-Authored-By: ' <<<"$(git log -1 --format=%B "$c")" || say "коммит $(git log -1 --format=%h "$c") без трейлера Co-Authored-By"
done

# Файлы, которые нельзя трогать.
has '(^|/)\.env($|\.)' && pick '(^|/)\.env' | grep -v example >/dev/null && say ".env в изменениях"
has 'openapi-breaking-exceptions\.yaml' && say "openapi-breaking-exceptions.yaml не редактируется"

# Platform web: prettier и eslint по изменённым файлам, типы (с e2e), литералы цвета, копия справки.
web=$(pick '^apps/platform/web/.*\.(ts|tsx|js|mjs|css|json|md)$' | sed 's#^apps/platform/web/##')
if [ -n "$web" ] || has '^docs/kb/'; then
  if [ ! -d apps/platform/web/node_modules ]; then
    say "apps/platform/web без зависимостей: make -C apps/platform install"
  else
    if [ -n "$web" ]; then
      step "prettier и eslint (Platform web, изменённые файлы)"
      (cd apps/platform/web && npx --no-install prettier --check $web >/dev/null 2>&1) || say "prettier: make -C apps/platform lint, затем prettier --write по файлам"
      lintable=$(printf '%s\n' $web | grep -E '\.(ts|tsx|js|mjs)$' || true)
      [ -n "$lintable" ] && { (cd apps/platform/web && npx --no-install eslint --quiet $lintable >/dev/null 2>&1) || say "eslint: cd apps/platform/web && npx eslint <файлы>"; }
      if grep -qE '\.(ts|tsx)$' <<<"$web"; then
        step "типы (tsc -b, включая e2e)"
        (cd apps/platform/web && pnpm -s typecheck >/dev/null 2>&1) || say "типы: cd apps/platform/web && pnpm typecheck"
      fi
      if grep -qE '\.(ts|tsx)$' <<<"$web"; then
        step "уведомления только через общий слой"
        (cd apps/platform/web && npx --no-install vitest run src/shared/notify/layerGuard.test.ts >/dev/null 2>&1) || say "уведомления: useNotify() из shared/notify/NotifyProvider вместо message/notification antd"
      fi
      if grep -qE '\.css$' <<<"$web"; then
        step "литералы цвета в CSS"
        (cd apps/platform/web && npx --no-install vitest run src/shared/ui/colorLiterals.test.ts >/dev/null 2>&1) || say "литералы цвета: замените на переменные --rt-* (vitest run src/shared/ui/colorLiterals.test.ts)"
      fi
    fi
    # Справка — при любой правке веба или docs/kb: после слияния с main копия отстаёт и без правки справки в ветке.
    if [ -n "$web" ] || has '^docs/kb/'; then
      step "копия справки совпадает с docs/kb/help"
      (cd apps/platform/web && npx --no-install vitest run src/features/help/articles.test.ts >/dev/null 2>&1) || say "справка: make -C apps/platform kb-sync и закоммитить копию"
    fi
  fi
fi

# «Сегодня» по UTC: с 00:00 до 05:00 по Ташкенту это вчерашний день (ночные красные тесты 30.11, дата договора
# по умолчанию). В добавленных строках веба — только companyToday()/companyDayKey() из shared/lib/dates.
utc_today=$(git diff -U0 "$base"...HEAD -- 'apps/platform/web/src' 'apps/cabinet/src' ':!*generated*' 2>/dev/null \
  | grep -E '^\+' | grep -vE '^\+\+\+' \
  | grep -E '(new Date\(\)|Date\.now\(\)\)?)\.toISOString\(\)\.(slice\(0, ?10\)|substring\(0, ?10\)|split\("T"\)\[0\])' || true)
if [ -n "$utc_today" ]; then
  printf '%s\n' "$utc_today" | head -3
  say "«сегодня» по UTC в вебе: используйте companyToday() / companyDayKey() (shared/lib/dates; в Кабинете — местная дата)"
fi

# Тексты: узбекский — латиница нового алфавита, без запрещённых слов.
if has 'i18n/(ru|uz|en)/|apps/cabinet/src/i18n/'; then
  step "сторож текстов (узбекский алфавит)"
  python3 scripts/tests/test_copy_guard_platform.py >/dev/null 2>&1 || say "тексты Платформы: python3 scripts/tests/test_copy_guard_platform.py"
  python3 scripts/tests/test_copy_guard_cabinet.py >/dev/null 2>&1 || say "тексты Кабинета: python3 scripts/tests/test_copy_guard_cabinet.py"
fi

# Python: ERP — black/isort/flake8 его make-целью; остальные — ruff по изменённым файлам.
if has '^apps/erp/backend/.*\.py$'; then
  step "оформление ERP (black, isort, flake8)"
  make -s -C apps/erp lint-backend >/dev/null 2>&1 || say "ERP: make -C apps/erp format, затем make -C apps/erp lint-backend"
fi
for app in crm/backend eds platform/bff; do
  py=$(pick "^apps/$app/.*\.py$")
  [ -z "$py" ] && continue
  step "ruff (apps/$app)"
  uvx -q ruff check --force-exclude $py >/dev/null 2>&1 || say "ruff check в apps/$app"
  uvx -q ruff format --force-exclude --check $py >/dev/null 2>&1 || say "ruff format в apps/$app"
done

# LINKS-1: адрес, который строит сервер, — настоящий экран веба. Секунды, stdlib.
if has '^apps/(crm|erp|eds|platform/bff)/.*\.py$|^infra/caddy/|^packages/contracts/web-routes/'; then
  step "адреса от серверов против карты маршрутов веба"
  out=$(python3 scripts/check_web_links.py 2>&1) || { printf '%s\n' "$out" | head -8; say "сервер строит адрес, которого нет на вебе: python3 scripts/check_web_links.py"; }
fi

# Миграции: один лист (Django) и одна голова (Alembic) на результате слияния с базой — две зелёные ветки,
# каждая со своей миграцией N поверх N-1, вместе ломают main.
step "миграции: один лист после слияния с $BASE"
merged=$(git merge-tree --write-tree HEAD "$BASE" 2>/dev/null | head -1)
if [ -n "$merged" ]; then
  tmp=$(mktemp -d)
  git archive "$merged" -- ':(glob)apps/erp/backend/*/migrations/*.py' apps/crm/backend/alembic/versions apps/eds/alembic/versions \
    | tar -x -C "$tmp"
  out=$(python3 "$GUARDS_DIR/migration_leaves.py" "$tmp" 2>&1); rc=$?
  if [ -n "$out" ]; then echo "$out"; blockers=$((blockers + $(printf '%s\n' "$out" | grep -c '^BLOCKER'))); fi
  [ "$rc" -ne 0 ] && ! grep -q '^BLOCKER' <<<"$out" && say "проверка миграций не запустилась (код $rc)"
  rm -rf "$tmp"
fi

# Контракт: совместимость с точкой ответвления (не с самой базой: отставшая ветка иначе «удаляет» чужие добавления).
if has '^packages/contracts/openapi/'; then
  step "совместимость контракта с точкой ответвления от $BASE"
  CONTRACTS_BASE_REF="$base" make -s -C packages/contracts openapi-compat >/dev/null 2>&1 \
    || say "контракт несовместим с $BASE: поднимите минорную версию на одну выше main и выполните make contracts"
fi

# Счётчики принятых программ (docs/PROGRAMS.md): рост — красный; сторож реестра программ. Секунды, stdlib.
step "счётчики программ и реестр программ"
out=$(python3 scripts/ratchets/check.py 2>&1) || { printf '%s\n' "$out" | grep '^RATCHET' | head -5; say "счётчик программы вырос: python3 scripts/ratchets/check.py (понизить базу — с --update)"; }
out=$(python3 scripts/ratchets/programs_guard.py 2>&1) || { printf '%s\n' "$out" | grep '^PROGRAMS' | head -5; say "реестр программ: python3 scripts/ratchets/programs_guard.py"; }

if [ "$blockers" -eq 0 ]; then echo "quick-guards: OK"; else echo "quick-guards: $blockers BLOCKER"; fi
[ "$blockers" -eq 0 ]
