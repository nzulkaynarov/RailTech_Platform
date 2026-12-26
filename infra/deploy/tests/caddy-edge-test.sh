#!/usr/bin/env bash
# Тест S0-5: граница наружу в Caddyfile.prod и Caddyfile.dev.
#  1. Домен ERP: /api/integration (машинный API, ходит только CRM по сети compose), /admin (Django admin) и /bus (приёмник шины
#     rt_bus, B3) снаружи — 404;
#     SEC-AUTH-1: снаружи только публичное (ссылки на КП и документы /api/v1/public/*, /media/*, /health) — оно доходит до
#     erp-backend; остальной API (в том числе вход сотрудника), портал, /ws и /static — 404; остальное — 302 в Платформу.
#     На домене CRM так же: форма заявки /api/v1/leads/web*, вебхук Telegram, /health и /ready; остальной API — 404,
#     адреса старых экранов — 302 в соответствующий раздел Платформы.
#  2. Через домены Cabinet и Платформы эти пути до erp-backend не доходят.
#  3. Служебные и закрытые пути не обходятся через двойной слэш, регистр и кодирование.
#  4. SEC-AUTH-1: тело запроса больше предела прокси на любом из четырёх доменов — 413; меньше — проходит.
# Без полного стенда: один контейнер caddy из образа make deploy-check + заглушки апстримов (тот же образ, `caddy respond`)
# в одноразовой сети. Все имена с суффиксом процесса, всё удаляется при выходе. Секретов не требует. Запуск: bash этот-файл
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../../.." && pwd)"
image="${CADDY_IMAGE:-caddy:2.11.7-alpine}"
tag="rt-s0-5-edge-$$"
bodies="$(mktemp -d)"
cleanup() {
  docker rm -f "$tag-caddy" "$tag-erp-backend" "$tag-cabinet-web" "$tag-platform-web" "$tag-platform-bff" \
    "$tag-crm-api" "$tag-crm-bot" >/dev/null 2>&1 || true
  docker network rm "$tag" >/dev/null 2>&1 || true
  rm -rf "${bodies:?}"
}
trap cleanup EXIT
fail() { echo "FAIL: $*"; exit 1; }

docker network create "$tag" >/dev/null
stub() { # имя сервиса (алиас в сети), порт, тело ответа
  # Заглушка дочитывает тело запроса (плейсхолдер в log_append), как настоящий бэкенд: иначе предел тела не проверить.
  printf '{\n\tauto_https off\n}\n:%s {\n\tlog_append body {http.request.body}\n\trespond "%s"\n}\n' "$2" "$3" \
    >"$bodies/$1.Caddyfile"
  chmod 644 "$bodies/$1.Caddyfile"
  docker run -d --rm --name "$tag-$1" --network "$tag" --network-alias "$1" \
    -v "$bodies/$1.Caddyfile:/etc/caddy/Caddyfile:ro" "$image" >/dev/null
}
stub erp-backend 8000 ERP-BACKEND
stub cabinet-web 80 CABINET-WEB
stub platform-web 8080 PLATFORM-WEB
stub platform-bff 8000 PLATFORM-BFF
stub crm-api 8000 CRM-API
stub crm-bot 8001 CRM-BOT
head -c 1048576 /dev/zero >"$bodies/small"
head -c $((2 * 1048576)) /dev/zero >"$bodies/medium"
head -c $((31 * 1048576)) /dev/zero >"$bodies/large"

port=""
label=""
start_caddy() { # Caddyfile, [-e VAR=значение ...]
  local file="$1"; shift
  docker rm -f "$tag-caddy" >/dev/null 2>&1 || true
  docker run -d --name "$tag-caddy" --network "$tag" -p 127.0.0.1::80 "$@" \
    -v "$file:/etc/caddy/Caddyfile:ro" "$image" >/dev/null
  port="$(docker port "$tag-caddy" 80/tcp | head -n1 | sed 's/.*://')"
  local i code
  for i in $(seq 1 30); do
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 -H 'Host: probe.invalid' "http://127.0.0.1:$port/" 2>/dev/null || true)"
    [[ "$code" != 000 && -n "$code" ]] && return 0
    sleep 1
  done
  docker logs "$tag-caddy" 2>&1 | tail -n 20
  fail "caddy не поднялся с $file"
}

# get <Host> <путь> -> «код тело»; --path-as-is: curl не нормализует ../ и // в пути
get() {
  local out
  out="$(curl -s --path-as-is --max-time 5 -H "Host: $1" -w ' %{http_code}' "http://127.0.0.1:$port$2" 2>/dev/null || true)"
  printf '%s %s' "${out##* }" "${out% *}"
}
expect() { # <Host> <путь> <код> [тело]
  local got; got="$(get "$1" "$2")"
  [[ "${got%% *}" == "$3" ]] || fail "$label: $1 $2 -> ${got%% *} (ожидается $3)"
  [[ -z "${4:-}" || "${got#* }" == "$4" ]] || fail "$label: $1 $2 -> тело «${got#* }» (ожидается «$4»)"
  echo "  ok  $1 $2 -> ${got%% *} ${got#* }"
}
expect_redirect() { # <Host> <путь> <конец адреса Location>: 302 в Платформу
  local loc
  loc="$(curl -s -o /dev/null --max-time 5 -H "Host: $1" -w '%{http_code} %{redirect_url}' "http://127.0.0.1:$port$2" 2>/dev/null || true)"
  [[ "${loc%% *}" == 302 && "${loc#* }" == *"$3" ]] || fail "$label: $1 $2 -> «$loc» (ожидается 302 на …$3)"
  echo "  ok  $1 $2 -> $loc"
}
expect_not_erp() { # <Host> <путь>: код любой, но ответ не от erp-backend
  local got; got="$(get "$1" "$2")"
  [[ "${got#* }" != ERP-BACKEND ]] || fail "$label: $1 $2 дошёл до erp-backend"
  echo "  ok  $1 $2 -> ${got%% *} ${got#* } (не erp-backend)"
}

expect_post() { # <Host> <путь> <файл тела> <код>
  local code
  code="$(curl -s -o /dev/null --max-time 30 -w '%{http_code}' -H "Host: $1" -H 'Content-Type: application/octet-stream' \
    --data-binary "@$bodies/$3" "http://127.0.0.1:$port$2" 2>/dev/null || true)"
  [[ "$code" == "$4" ]] || fail "$label: POST $1 $2 (тело $3) -> $code (ожидается $4)"
  echo "  ok  POST $1 $2 (тело $3) -> $code"
}

check_edge() { # <ERP-host> <Cabinet-host> <Platform-host> <CRM-host>
  local erp="$1" cab="$2" plat="$3" crm="$4" p h
  echo "[$label]"
  # 1. ERP: закрыто снаружи.
  for p in /api/integration /api/integration/ /api/integration/v1/health /api/integration/v1/deals/1 \
           /admin /admin/ /admin/login/ /admin/core/user/ /mcp /mcp/erp/ /bus /bus/v1/events; do
    expect "$erp" "$p" 404
  done
  # ERP: вход сотрудника и остальной API снаружи не публикуются (SEC-AUTH-1) — сотрудники ходят только через Платформу.
  for p in /api/v1/auth/token/ /api/v1/auth/token/refresh/ /api/v1/auth/login/2fa/ /api/v1/auth/forgot-password/ \
           /api/v1/auth/reset-password/ /api/v1/auth/setup-password/ /api/v1/auth/sso/exchange/ /api/v1/auth/logout/ \
           /api/v1/auth/ws-ticket/ /api/v1/auth/sessions/ /api/v1/auth/2fa/setup/ /api/v1/accounts/me/ \
           /api/v1/accounts/users/ /api/v1/setup/status/ /api/v1/health/ /api/v1/admin/email-templates/ /api/v1 \
           /api/schema/ /api/portal/v1/me /api /ws/notifications/ /static/admin/css/base.css; do
    expect "$erp" "$p" 404
  done
  # ERP: публичное доходит до erp-backend — ссылки на КП и документы из писем, их картинки, проверка здоровья.
  for p in /api/v1/public/quotes/tkn/ /api/v1/public/quotes/tkn/accept/ /api/v1/public/quote-page.js \
           /api/v1/public/documents/tkn/ /api/v1/public/doc-links/tkn/ /media/categories/1/icon/a.png /health /health/; do
    expect "$erp" "$p" 200 ERP-BACKEND
  done
  # Старых экранов ERP нет: адреса ведут на главную Платформы.
  expect_redirect "$erp" / "$plat/"
  expect_redirect "$erp" /requests "$plat/"
  expect_redirect "$erp" /administrator "$plat/"   # префикс по сегменту пути: /administrator — не /admin
  # CRM: снаружи — форма заявки, вебхук Telegram и проверки здоровья; адреса старых экранов — в тот же раздел Платформы.
  expect "$crm" /api/v1/leads/web 200 CRM-API
  expect "$crm" /api/v1/leads/web/token 200 CRM-API
  expect "$crm" /health 200 CRM-API
  expect "$crm" /ready 200 CRM-API
  expect "$crm" /telegram/webhook 200 CRM-BOT
  for p in /api/v1/auth/login /api/v1/auth/refresh /api/v1/auth/forgot-password /api/v1/auth/reset-password \
           /api/v1/auth/sso/token /api/v1/me /api/v1/leads /api/v1/leads/1 /api/v1/leads/web/1 /api/v1/leads/webx \
           /api/v1/users /api/v1/stream /api/v1/setup/status /api/v1 /api; do
    expect "$crm" "$p" 404
  done
  expect_redirect "$crm" / "$plat/"
  expect_redirect "$crm" /leads/42 "$plat/crm/leads"
  expect_redirect "$crm" /inbox "$plat/crm/leads?scope=waiting"
  expect_redirect "$crm" /clients/7 "$plat/crm/clients"
  expect_redirect "$crm" /dashboard "$plat/"
  # 3. Обходы: двойной слэш, регистр, кодирование, ../ — 404 либо не erp-backend.
  for p in //admin/ //api/integration/v1/health /ADMIN/ /Admin/ /API/integration/v1/health /%61dmin/ /api/%69ntegration/v1/health \
           /static/../admin/ /./admin/; do
    expect_not_erp "$erp" "$p"
  done
  # Закрытое не открывается обходом через публичный префикс: двойной слэш, регистр, кодирование, ../.
  for p in //api/v1/auth/token/ /API/v1/auth/token/ /api/v1/%61uth/token/ /api/v1/public/../auth/token/ \
           /api/v1/public/%2e%2e/auth/token/ /media/../api/v1/auth/token/; do
    expect_not_erp "$erp" "$p"
  done
  for p in //api/v1/auth/login /API/v1/auth/login /api/v1/leads/web/../../auth/login; do
    local got; got="$(get "$crm" "$p")"
    [[ "${got#* }" != CRM-API ]] || fail "$label: $crm $p дошёл до crm-api"
    echo "  ok  $crm $p -> ${got%% *} (не crm-api)"
  done
  # 4. Предел тела запроса на каждом домене.
  expect_post "$erp" /api/v1/public/quotes/tkn/accept/ small 200
  expect_post "$erp" /api/v1/public/quotes/tkn/accept/ large 413
  expect_post "$crm" /api/v1/leads/web small 200
  expect_post "$crm" /api/v1/leads/web large 413
  expect_post "$cab" /api/portal/v1/files small 200
  expect_post "$cab" /api/portal/v1/files large 413
  expect_post "$plat" /api/v1/eds/files small 200
  expect_post "$plat" /api/v1/eds/files large 413
  expect_post "$plat" /api/v1/me/avatar small 200
  expect_post "$plat" /api/v1/me/avatar medium 413   # прежний, более узкий предел фото профиля сохранён
  expect_post "$plat" /api/v1/eds/files medium 200
  # 2. Cabinet и Платформа: машинный API и admin ERP не проксируются.
  for h in "$cab" "$plat"; do
    for p in /api/integration/v1/health /api/integration /admin /admin/ /admin/login/ /bus/v1/events; do
      expect_not_erp "$h" "$p"
    done
  done
  expect "$cab" /admin/ 200 CABINET-WEB
  expect "$cab" /api/portal/v1/me 200 ERP-BACKEND
  expect "$cab" /media/catalog/a.jpg 200 ERP-BACKEND
  expect "$plat" /admin/ 200 PLATFORM-WEB
  expect "$plat" /api/integration/v1/health 200 PLATFORM-BFF
  # B5: приёмник шины BFF (/bus/v1/events) снаружи не публикуется — ни в BFF, ни в статику SPA.
  for p in /bus/v1/events /bus /bus/ //bus/v1/events /BUS/v1/events; do
    expect_not_erp "$plat" "$p"
  done
  expect "$plat" /bus/v1/events 404
  expect "$plat" /bus/ 404
  expect "$plat" /api/v1/events/stream 200 PLATFORM-BFF   # сам поток SSE — через /api/*
}

# Prod: адреса сайтов — http://…, чтобы Caddy не пытался получить сертификат; маршруты те же.
label="Caddyfile.prod"
start_caddy "$root/infra/caddy/Caddyfile.prod" -e ACME_EMAIL=a@example.com \
  -e CRM_DOMAIN=http://crm.example.org -e ERP_DOMAIN=http://erp.example.org \
  -e CABINET_DOMAIN=http://cabinet.example.org -e PLATFORM_DOMAIN=http://platform.example.org
check_edge erp.example.org cabinet.example.org platform.example.org crm.example.org

label="Caddyfile.dev"
start_caddy "$root/infra/caddy/Caddyfile.dev"
check_edge erp.localhost cabinet.localhost platform.localhost crm.localhost

echo "caddy-edge-test: ok"
