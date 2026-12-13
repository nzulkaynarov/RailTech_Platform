#!/usr/bin/env bash
# Тест DEPLOY-FETCH-PERMS: crm_rbac_readable (lib.sh) падает, когда crm-api не читает /app/casbin, и проходит, когда читает.
# docker подменён заглушкой; env и compose не нужны. Запуск: bash этот-файл
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/casbin"
# заглушка docker: выполняет python-код из `exec -T crm-api python -c`, подменяя /app/casbin на каталог теста
cat > "$tmp/bin/docker" <<STUB
#!/usr/bin/env bash
code="\${@: -1}"
exec python3 -I -c "\${code//\\/app\\/casbin\\//$tmp/casbin/}"
STUB
chmod +x "$tmp/bin/docker"
fails=0
run() ( export PATH="$tmp/bin:$PATH" RT_ROOT="$tmp" RT_ENV_FILE="$tmp/env"; : > "$tmp/env"
  # shellcheck source=infra/deploy/lib.sh
  source "$here/../lib.sh"; compose() { shift; docker "$@"; }; crm_rbac_readable /rel ) 2>/dev/null
expect() { # <описание> <0|1>: результат run
  run; local rc=$?; [[ $rc == 0 && $2 == 0 || $rc != 0 && $2 == 1 ]] || { echo "FAIL $1 (rc=$rc)"; fails=$((fails + 1)); }
}
echo m > "$tmp/casbin/model.conf"; echo p > "$tmp/casbin/policy.seed.csv"
expect "файлы читаются" 0
if [[ "$(id -u)" != 0 ]]; then chmod 000 "$tmp/casbin/model.conf"; expect "model.conf нечитаем" 1; chmod 644 "$tmp/casbin/model.conf"; fi
rm "$tmp/casbin/policy.seed.csv"; expect "нет policy.seed.csv" 1
[[ "$fails" -eq 0 ]] || { echo "crm-rbac-readable-test: провалов $fails"; exit 1; }
echo "crm-rbac-readable-test: ok"
