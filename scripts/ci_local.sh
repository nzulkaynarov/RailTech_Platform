#!/usr/bin/env bash
# Локальный CI ансамбля — те же задания, что .github/workflows/ci.yml, на этом компьютере (Docker Desktop).
# Гейт мержа, пока GitHub Actions недоступен (биллинг аккаунта; DECISIONS 2026-10-13). Запуск: make ci-local.
# Платных вызовов моделей нет. legacy/b2b не проверяется (ORCHESTRATOR §3.11).
set -euo pipefail

# `make ci-local args="--quick"` отдаёт переменную args вложенным make (MAKEFLAGS и окружение), и цели вроде
# erp test-backend (args="<pytest-аргументы>") получают чужой --quick. Задания видят чистое окружение make.
unset MAKEFLAGS MFLAGS MAKELEVEL args

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ALL=(gitleaks crm contracts tokens infra erp cabinet cabinet-layout cabinet-image platform eds rt-bus rt-docs crm-integration crm-build crm-audit platform-e2e cpu-baseline)
GITLEAKS_IMAGE=ghcr.io/gitleaks/gitleaks:v8.30.1
CADDY_IMAGE=caddy:2.11.7-alpine
LOGS="$ROOT/.ci-local"

usage() {
  cat <<EOF
Локальный CI ансамбля (как .github/workflows/ci.yml).

  scripts/ci_local.sh                      все задания, кроме crm-audit, platform-e2e и cpu-baseline
  scripts/ci_local.sh --full               всё, включая platform-e2e (Playwright), crm-audit и cpu-baseline
  scripts/ci_local.sh crm contracts        только выбранные
  scripts/ci_local.sh --quick              без crm-integration и crm-build (быстрый гейт)
  scripts/ci_local.sh --force              не пропускать уже зелёные на этом дереве задания (или CI_LOCAL_FORCE=1);
                                           make ci-local args="--force". Сочетается с остальными флагами и именами заданий.

Пропуск уже зелёного: после успеха задание пишет штамп .ci-local/<задание>.ok с ключом — хешем дерева (коммит + незакоммиченные
и неотслеживаемые, но не игнорируемые файлы; тот же скрипт входит в дерево) плюс «внешнее»: для gitleaks — HEAD (сканируется
история), для contracts — база oasdiff (точка ответвления от origin/main). Тот же ключ на следующем запуске — «пропуск»; любая правка файла, новый коммит
или merge меняют ключ, и задание идёт заново. Провал удаляет штамп. Не штампуются: crm-audit (база уязвимостей меняется сама).

Задания:
  gitleaks          секреты в истории текущей ветки (.gitleaks.toml, legacy/ в allowlist), ссылки документации,
                    тесты сборщика «Что нового» и мягкая проверка помощи (scripts/tests, scripts/help_freshness.py)
  crm               make check-crm (ruff, mypy, eslint, prettier, tsc, unit) + OpenAPI CRM (packages/contracts/openapi/crm.yaml) без диффа
  contracts         make contracts (в т. ч. совместимость событий и oasdiff по OpenAPI с точкой ответвления от origin/main) + чистый generated
  tokens            make -C packages/ui-tokens check
  infra             docker compose config (dev + observability) и caddy validate
  erp, cabinet      make check-erp | make check-cabinet (до M1/M2 — пропуск внутри цели)
  cabinet-layout    every Cabinet screen on the portal mock at 1512, 820 and 390: layout rules and axe (Playwright)
  cabinet-image     the Cabinet image as Images builds it (context apps/cabinet only); the image is removed after the build
  platform          make check-platform (ruff, mypy, pytest bff; eslint, tsc, vitest web; клиент orval и токены свежие)
  eds               make check-eds — сервис документооборота: ruff, mypy --strict, pytest на одноразовом postgres:17 (миграции, шина, вход, права)
  rt-bus            make check-rt-bus — библиотека шины: ruff, mypy, миграция Django, pytest на одноразовом postgres:17
  rt-docs           make check-rt-docs — документы: ruff, mypy, pytest с эталонными PDF в одноразовом контейнере (без сети)
  crm-integration   apps/crm/scripts/test_int_local.sh — одноразовые Postgres 17 и RustFS
  crm-build         образ CRM backend (prod) и backup с проверкой pg_dump 17
  crm-audit         apps/crm/scripts/ci_local.sh audit — pip-audit
  platform-e2e      make -C apps/platform e2e — Playwright + axe на MSW (BFF и стенд не нужны); chromium
                    ставится при первом запуске (pnpm exec playwright install chromium)
  cpu-baseline      как cpu-common и cpu-image в ci.yml (S0-7): самопроверка механики + сборка каждого образа прода linux/amd64
                    и его старт под эмуляцией CPU qemu64 (scripts/qemu_cpu_check.sh); на Mac arm64 долго, образы по одному

Стенд ансамбля и его БД не используются. Логи — .ci-local/<задание>.log. Код выхода 1 при любом сбое.
Прогон с тяжёлыми заданиями сам встаёт в общую очередь машины (команда heavy, если она есть): ждёт свободной памяти и
идёт по одному; состояние — heavy --status, заявка — RT_HEAVY_MEM (10 ГБ; лёгкий набор с contracts — 3), без очереди — RT_HEAVY_QUEUE=0.
Нехватка памяти Docker (OOM, код 137) — запускайте при остановленном стенде (make down) или
увеличьте память Docker Desktop (Settings → Resources, 10–12 ГБ).
EOF
}

FORCE="${CI_LOCAL_FORCE:-0}"
STAGES=()
for a in "$@"; do
  case "$a" in
    -h | --help) usage; exit 0 ;;
    --force) FORCE=1 ;;
    --quick) STAGES=(gitleaks crm contracts tokens infra erp cabinet platform eds rt-bus) ;;
    --full) STAGES=("${ALL[@]}") ;;
    *) STAGES+=("$a") ;;
  esac
done
[ ${#STAGES[@]} -eq 0 ] && STAGES=(gitleaks crm contracts tokens infra erp cabinet cabinet-layout cabinet-image platform eds rt-bus rt-docs crm-integration crm-build)
# platform-e2e всегда после platform: check-platform пересоздаёт src/shared/api/generated (orval), и vite e2e на лету
# перезапускается/теряет модули (ERR_CONNECTION_REFUSED). Стадии идут строго по одной; порядок фиксируем явно.
if [[ " ${STAGES[*]} " == *" platform-e2e "* ]]; then
  _rest=()
  for s in "${STAGES[@]}"; do [ "$s" = platform-e2e ] || _rest+=("$s"); done
  STAGES=(${_rest[@]+"${_rest[@]}"} platform-e2e) # bash 3.2 (macOS): пустой массив под set -u
fi
for s in "${STAGES[@]}"; do
  [[ " ${ALL[*]} " == *" $s "* ]] || { echo "Неизвестное задание: $s"; usage; exit 2; }
done
command -v docker >/dev/null && docker info >/dev/null 2>&1 \
  || { echo "Docker не запущен: open -a Docker, затем повторите."; exit 1; }
mkdir -p "$LOGS"

# --- Пропуск уже зелёных заданий: штамп .ci-local/<задание>.ok с ключом дерева -------------------------------------------
# Дерево = коммит + незакоммиченные + неотслеживаемые (не игнорируемые) файлы: во временном индексе (основной не трогаем,
# в worktree работает) read-tree HEAD → add -A → write-tree. Сбой вычисления ключа = ключа нет: не пропускаем и не штампуем.
tree_sha() {
  local tmp sha rc=0
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/ci-local-idx.XXXXXX")" || return 1
  sha="$(cd "$ROOT" \
    && GIT_INDEX_FILE="$tmp/index" git read-tree HEAD \
    && GIT_INDEX_FILE="$tmp/index" git add -A \
    && GIT_INDEX_FILE="$tmp/index" git write-tree)" || rc=$?
  rm -rf "$tmp"
  [ $rc -eq 0 ] && [ -n "$sha" ] && printf '%s' "$sha"
}

# Что, кроме дерева, влияет на итог задания: gitleaks сканирует историю (HEAD), contracts сравнивает с базой — точкой
# ответвления HEAD от origin/main (contracts_base; уход main вперёд штамп не сбрасывает).
stage_extra() {
  case "$1" in
    gitleaks) git -C "$ROOT" rev-parse HEAD ;;
    contracts) git -C "$ROOT" rev-parse --verify -q "$(contracts_base)" || echo none ;;
    *) echo - ;;
  esac
}

# Ключ задания: хеш от дерева (2-й аргумент или вычисляется), внешнего и имени задания; пусто, если дерево не вычислилось
# или задание не штампуется.
stage_key() {
  local tree="${2:-}" extra
  case "$1" in crm-audit) return 0 ;; esac
  [ -n "$tree" ] || tree="$(tree_sha)" || return 0
  extra="$(stage_extra "$1")" || extra=none
  printf 'ci_local/v1 %s %s %s\n' "$1" "$tree" "$extra" | git hash-object --stdin
}

stage_stamp_ok() { [ -n "$2" ] && [ -f "$LOGS/$1.ok" ] && [ "$(cat "$LOGS/$1.ok")" = "$2" ]; }

stage_gitleaks() {
  # В git worktree `.git` — файл со ссылкой на общий каталог за пределами $ROOT; без него в контейнере git не видит историю
  # и gitleaks сканирует 0 коммитов. Общий каталог монтируется по тому же абсолютному пути (в основном checkout — ничего лишнего).
  local common mounts=(-v "$ROOT:/repo") out
  common="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir)"
  [ "$common" = "$ROOT/.git" ] || mounts+=(-v "$common:$common:ro")
  out="$(docker run --rm "${mounts[@]}" -w /repo "$GITLEAKS_IMAGE" \
    git --redact --config .gitleaks.toml --log-opts=HEAD . 2>&1)" || { printf '%s\n' "$out"; return 1; }
  printf '%s\n' "$out"
  # 0 просканированных коммитов — не «чисто», а сломанный доступ к истории
  if printf '%s' "$out" | grep -Eq '(^|[^0-9])0 commits scanned'; then
    echo "gitleaks просканировал 0 коммитов — история недоступна в контейнере"
    return 1
  fi
  (cd "$ROOT" && scripts/check-doc-links.sh)   # как шаг задания gitleaks в ci.yml (DOCS-1)
  # W-REL, как шаг задания gitleaks в ci.yml: тесты сборщика «Что нового» и мягкая проверка помощи (предупреждения, не сбой)
  (cd "$ROOT" && python3 -m unittest discover -s scripts/tests && python3 scripts/help_freshness.py --base origin/main)
}

stage_crm() {
  (cd "$ROOT" && make check-crm)
  (cd "$ROOT/apps/crm/backend" && uv run ruff check --config pyproject.toml ../scripts \
    && uv run ruff format --config pyproject.toml --check ../scripts)
  (cd "$ROOT/apps/crm" && make openapi && git diff --exit-code -- ../../packages/contracts/openapi/crm.yaml) \
    || { echo "OpenAPI CRM устарел — make -C apps/crm openapi и закоммитьте"; return 1; }
}

# База совместимости контракта локально — точка ответвления HEAD от origin/main (DECISIONS 2026-10-28): ветка, отставшая от
# main, не краснеет от чужих слитых изменений и не обязана делать merge main ради зелёного. Итог слияния с вершиной main
# проверяет CI на PR (там CONTRACTS_BASE_REF=origin/main). Явный CONTRACTS_BASE_REF — как задан.
contracts_base() {
  [ -n "${CONTRACTS_BASE_REF:-}" ] && { echo "$CONTRACTS_BASE_REF"; return; }
  git -C "$ROOT" merge-base HEAD origin/main 2>/dev/null || echo origin/main
}

stage_contracts() {
  # Совместимость схем событий (L8) и OpenAPI (oasdiff, ADR-0016) — против точки ответвления от свежей origin/main; без сети —
  # от последней скачанной. oasdiff — закреплённый образ в одноразовом контейнере (нужен Docker; образ тянется при первом запуске).
  (cd "$ROOT" && git fetch --no-tags --quiet origin main) \
    || echo "contracts: git fetch origin main не удался — сравнение с локальной origin/main"
  (cd "$ROOT" && CONTRACTS_BASE_REF="$(contracts_base)" make contracts \
    && git diff --exit-code -- packages/contracts/generated \
    && [ -z "$(git status --porcelain --untracked-files=all -- packages/contracts/generated)" ]) \
    || { echo "make contracts упал или packages/contracts/generated устарел — make contracts и закоммитьте"; return 1; }
}

stage_tokens() { (cd "$ROOT" && make -C packages/ui-tokens check); }

stage_infra() {
  local envfile
  envfile=$(mktemp)
  sed 's/CHANGE_ME/ci-only-value/' "$ROOT/.env.example" >"$envfile"
  docker compose -f "$ROOT/infra/compose/base.yml" -f "$ROOT/infra/compose/dev.yml" \
    --env-file "$envfile" --profile observability config -q
  rm -f "$envfile"
  docker run --rm -v "$ROOT/infra/caddy/Caddyfile.dev:/etc/caddy/Caddyfile:ro" "$CADDY_IMAGE" \
    caddy validate --config /etc/caddy/Caddyfile
  # Прод-конфиги (FIX-54, G-12; M5-INF-01c) — те же шаги, что в ci.yml (job infra): CHANGE_ME → заглушка, секретов нет.
  local prod_env
  prod_env=$(mktemp)
  sed 's/CHANGE_ME/ci-only-value/' "$ROOT/infra/.env.prod.example" >"$prod_env"
  RT_IMAGE_TAG=ci-only docker compose -f "$ROOT/infra/compose/base.yml" -f "$ROOT/infra/compose/prod.yml" \
    --env-file "$prod_env" --profile observability --profile kb-ingest config -q
  RT_IMAGE_TAG=ci-only docker compose -f "$ROOT/infra/compose/db.yml" --env-file "$prod_env" config -q
  rm -f "$prod_env"
  docker run --rm \
    -e ACME_EMAIL=ci@example.com -e CRM_DOMAIN=crm.example.org -e ERP_DOMAIN=erp.example.org -e CABINET_DOMAIN=cabinet.example.org -e PLATFORM_DOMAIN=platform.example.org \
    -v "$ROOT/infra/caddy/Caddyfile.prod:/etc/caddy/Caddyfile:ro" "$CADDY_IMAGE" \
    caddy validate --config /etc/caddy/Caddyfile
}

stage_erp() {
  (cd "$ROOT" && make check-erp)
  # Дрейф схемы ERP (FIX-40): schema.json и erp-internal.yaml совпадают с выгрузкой из кода.
  (cd "$ROOT" && make -C apps/erp openapi-check) \
    || { echo "Схема ERP устарела — make -C apps/erp openapi и закоммитьте schema.json и erp-internal.yaml"; return 1; }
}
stage_cabinet() { (cd "$ROOT" && make check-cabinet); }
# Like job cabinet-layout in ci.yml: the portal is a mock (MSW), Playwright starts Vite itself (port E2E_LAYOUT_PORT).
stage_cabinet-layout() {
  (cd "$ROOT/apps/cabinet" && npx playwright install chromium && npm run test:e2e:layout)
}
stage_platform() { (cd "$ROOT" && make check-platform); }
# Как job eds в ci.yml; PostgreSQL — одноразовый контейнер apps/eds/scripts/with_pg.sh (стенд не трогается).
stage_eds() { (cd "$ROOT" && make -C apps/eds install && make check-eds); }
# Как job rt-bus в ci.yml; PostgreSQL — одноразовый контейнер packages/rt-bus/scripts/with_pg.sh (стенд не трогается).
stage_rt-bus() { (cd "$ROOT" && make -C packages/rt-bus install && make check-rt-bus); }
# Как job rt-docs в ci.yml (D-DOC1); рендер PDF — одноразовый контейнер packages/rt-docs/docker/test.Dockerfile.
stage_rt-docs() { (cd "$ROOT" && make -C packages/rt-docs install && make check-rt-docs); }

stage_crm-integration() {
  local status=0
  "$ROOT/apps/crm/scripts/test_int_local.sh" || status=$?
  "$ROOT/apps/crm/scripts/test_int_local.sh" --down
  return $status
}

# Like job cabinet-image in ci.yml: catches code that reaches outside the build context (apps/cabinet).
stage_cabinet-image() {
  docker build -q -t rt-cabinet:ci-local "$ROOT/apps/cabinet" >/dev/null
  docker image rm rt-cabinet:ci-local >/dev/null
}
stage_crm-build() {
  # Шина событий rt_bus (L14) и клиент шлюза ИИ (ADR-0035): пакеты и контракт — именованные контексты Dockerfile CRM.
  local bus_contexts=(--build-context "rtbus=$ROOT/packages/rt-bus" --build-context "contracts=$ROOT/packages/contracts"
    --build-context "rtai=$ROOT/packages/rt-ai")
  docker build -q --target prod "${bus_contexts[@]}" -t rt-platform-crm-backend:ci "$ROOT/apps/crm/backend" >/dev/null
  docker build -q --target backup "${bus_contexts[@]}" -t rt-platform-crm-backup:ci "$ROOT/apps/crm/backend" >/dev/null
  docker run --rm rt-platform-crm-backup:ci /usr/lib/postgresql/17/bin/pg_dump --version \
    | grep -q "pg_dump (PostgreSQL) 17"
  docker run --rm rt-platform-crm-backup:ci /app/ops/backup.sh --help >/dev/null
}

stage_crm-audit() { "$ROOT/apps/crm/scripts/ci_local.sh" audit; }

# Как job platform-e2e в ci.yml: браузер Playwright ставится (быстро, если уже есть), vite --mode mock поднимает сам playwright.config.ts.
# Порт — E2E_PORT (по умолчанию 4173); если другой worktree уже занял порт, прогон падает, а не идёт в чужой сервер.
stage_platform-e2e() {
  (cd "$ROOT/apps/platform/web" && pnpm exec playwright install chromium)
  (cd "$ROOT" && make -C apps/platform e2e)
}

# S0-7: образы прода стартуют под эмуляцией CPU qemu64 (прод-VPS без x86-64-v2). Образы собираются и удаляются по одному.
stage_cpu-baseline() {
  "$ROOT/scripts/qemu_cpu_check.sh" selftest
  "$ROOT/scripts/qemu_cpu_check.sh" run
}

# Общая очередь машины (scripts/heavy-queue.sh, DECISIONS 2026-12-26): прогон, запущенный напрямую, сам встаёт в неё с заявкой
# RT_HEAVY_MEM ГБ (10) и перезапускается, когда память свободна; запущенный уже через `heavy` второй раз не ждёт. Только
# лёгкие задания (gitleaks, tokens, infra) очереди не ждут. В CI очереди нет.
# Лёгкий набор (DECISIONS 2027-01-02) — только contracts, gitleaks, tokens, infra. Замер 2027-01-02: по памяти до ~0,6 ГБ
# на прогон; contracts — около одного ядра (короткие всплески до полутора), gitleaks в контейнере — 1–2 ядра со всплесками
# выше. Заявка 10 ГБ и слот тяжёлых проверок на 11 минут ставили из-за такого прогона в очередь всю машину. Для набора с
# contracts заявка 3 ГБ; набор без contracts в общую очередь не встаёт, как и раньше. Полоса слотов своя
# (RT_HEAVY_LANE=light, scripts/heavy-lock.sh): слоты тяжёлых проверок лёгкий набор не занимает.
. "$ROOT/scripts/heavy-queue.sh"
needs_queue=0
light_only=1
for s in "${STAGES[@]}"; do
  case "$s" in gitleaks | tokens | infra) ;; *) needs_queue=1 ;; esac
  case "$s" in contracts | gitleaks | tokens | infra) ;; *) light_only=0 ;; esac
done
queue_mem=10
if [ "$light_only" = 1 ]; then
  queue_mem=3
  export RT_HEAVY_LANE=light
else
  unset RT_HEAVY_LANE
fi
[ "$needs_queue" = 0 ] || rt_heavy_queue_enter "${RT_HEAVY_MEM:-$queue_mem}" "$0" "$@"
# Свой предел тяжёлых проверок (два слота, scripts/heavy-lock.sh): весь прогон — один слот; задания внутри его не берут.
. "$ROOT/scripts/heavy-lock.sh"

declare -a RESULT=()
failed=0
for s in "${STAGES[@]}"; do
  tree="$(tree_sha || true)"
  key=""
  [ -z "$tree" ] || key="$(stage_key "$s" "$tree")"
  if [ "$FORCE" != 1 ] && stage_stamp_ok "$s" "$key"; then
    echo "━━ $s ━━ пропуск: зелёная на этом дереве (${key:0:10}); принудительно — --force"
    RESULT+=("↷ $s  пропуск: зелёная на этом дереве (${key:0:10})")
    continue
  fi
  echo "━━ $s ━━ (лог: .ci-local/$s.log)"
  start=$(date +%s)
  set +e
  (
    set -euo pipefail
    "stage_$s"
  ) >"$LOGS/$s.log" 2>&1
  rc=$?
  set -e
  rm -f "$LOGS/$s.ok"
  if [ $rc -eq 0 ]; then
    RESULT+=("✔ $s  $(($(date +%s) - start)) с")
    # Штамп — только если дерево за время задания не изменилось (генерация файлов не должна выдавать себя за «зелёное»).
    # Внешнее (origin/main после fetch в contracts) берётся заново: задание прошло против него.
    if [ -n "$key" ] && [ "$(tree_sha || true)" = "$tree" ]; then
      stage_key "$s" "$tree" >"$LOGS/$s.ok"
    fi
  else
    RESULT+=("✘ $s  $(($(date +%s) - start)) с — tail -50 .ci-local/$s.log")
    failed=1
  fi
  tail -3 "$LOGS/$s.log"
done
echo
printf '%s\n' "${RESULT[@]}"
[ $failed -eq 0 ] && echo "Локальный CI зелёный — можно открывать PR." || echo "Есть сбои — смотрите логи выше."
exit $failed
