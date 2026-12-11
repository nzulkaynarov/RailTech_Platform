#!/usr/bin/env bash
# Тест OFFSITE-CHUNKS: крупный объект на Яндекс Диск уходит кусками и докачивается по кускам (infra/offsite/offsite-sync.sh, copy_big;
# читает куски накладка rclone chunker). «Яндекс» — настоящий WebDAV-сервер `rclone serve webdav` в контейнере закреплённого образа
# rclone, полоса сервера ограничена (10 МиБ/с); часть базовой копии — 96 МиБ, кусок — 16 МиБ (6 кусков).
#  1. Докачка между запусками: срок копии (OFFSITE_RUN_TIMEOUT_S) кончается посреди объекта → итог fail/timeout, на «Диске» лежат только
#     последние куски, объект целым не виден (куски пишутся с последнего к первому).
#  2. Обрывы связи: сервер обрывается `kill -9` на 2 с каждые 6 с (раньше, чем уходит целый объект). Копия доходит до конца, каждый
#     кусок выгружен ровно один раз за всё время (уже лежащие не перезаливаются), на «Диске» 6 кусков по 16 МиБ.
#  3. Прежние обычные файлы на «Диске» (без суффикса куска) не перезаливаются и не удаляются; повтор копии ничего не выгружает.
#  4. Круг: копия с «Диска» через накладку (как restore-from-offsite.sh) совпадает с источником по sha256; удаление объекта через накладку
#     убирает все куски (срок хранения).
#  5. Прогон при потолке виртуальной памяти 8 ГиБ (небольшой VPS): кусок 16M и 32M (верхняя граница) выгружаются, а без суффикса «B»
#     у --streaming-upload-cutoff (мутация) падают. Объект без куска-обрывка: обычный файл с именем объекта и лишние куски убираются, итог
#     ok только при совпадении размера через накладку.
#  7. OFFSITE-SLOW-LINK: «Диск» отдаёт 20 КБ/с (кусок 16 МиБ не уходит за срок попытки OFFSITE_PART_TIMEOUT_S=4): каждая попытка
#     обрывается по сроку, а не висит минутами; offsite_part_retry несёт seconds и error, в статусе — последняя ошибка, итог fail/network.
#     Мутация: без `timeout` вокруг rclone (и с прежним --timeout 5m) две попытки не кончаются за 330 с.
#  8. OFFSITE-SLOW-LINK, причина сбоя на проде: «Диск» принимает кусок, но отвечает на PUT позже, чем rclone ждёт заголовки ответа
#     («timeout awaiting response headers»). Кусок обязан дойти (ожидание ответа ограничено только сроком попытки); если ответ пришёл
#     позже срока, а кусок уже лёг целиком, он принимается (offsite_part_late), а не удаляется. Причина rclone видна в событии.
#     Мутации: фиксированное короткое ожидание ответа — копия падает; удаление куска без проверки размера — копия падает.
#  9. OFFSITE-ADAPTIVE-CHUNK: «Диск» рвёт PUT крупнее 10 МБ через 4 с (EOF, как на проде; прокси), куски 8M проходят — размер вдвое
#     меньше (offsite_chunk_shrunk с from/to/seconds), копия доходит (ok), объект через накладку совпадает с источником по sha256, размер
#     сохранён в state/chunk_bytes и следующий запуск пишет им же (меньший из заданного и сохранённого); удаление файла возвращает заданный.
#     Мутация: без уменьшения копия падает.
# 10. Охрана смены размера: на «Диске» лежат куски другого размера (по 8M при кусках 16M); срок копии кончается раньше, чем дойдёт до них, —
#     все куски прежнего размера убраны (NOTICE), склейки разных размеров нет; полный запуск даёт объект с тем же sha256.
#     Мутация: без охраны чужие куски остаются.
# 11. Смесь схем (OFFSITE-ADAPTIVE-CHUNK, ревью): объект 88 МиБ = 5×16M + 8M; хвост 8M уже лёг, кусок 5 рвётся дважды → размер 8M. Старый
#     кусок 006 равен по размеру нужному для 006 новой схемы — решать по размерам нельзя: при уменьшении куски объекта убираются все.
#     sha256 через накладку совпадает. Мутация: без этого (и без метки размера записи) объект склеен неверно.
# 12. Между запусками: метка объекта state/chunks/<хэш пути> (размер, которым писались его куски) не равна действующему — куски неполного объекта
#     убираются все. Мутация без метки оставляет чужой кусок и портит sha256.
# 13. Демон: две попытки в одном процессе (`locked_run &` в подоболочке). Вторая пишет сохранённым 8M и не трогает лежащие куски (11 кусков
#     выгружены по одному разу). Мутация: без чтения chunk_bytes в начале попытки вторая идёт 16M и стирает лежащее.
# 15. Два объекта (метка у каждого своя): A (88 МиБ) лёг частично кусками 16M, затем объект B уменьшает размер до 8M (общая метка сменилась бы на 8M),
#     затем снова A при 8M; хвост 8M объекта A прежней схемы по размеру равен нужному новой — без своей метки у A он остался бы в объекте.
#     sha256 обоих через накладку совпадает. Мутация: общая метка (не снимается) — A склеен неверно.
# 16. Сбой очистки не принимается на веру: DELETE устаревшего куска не проходит → итог fail, объект не выгружается; следующий запуск с
#     рабочим DELETE даёт верный sha256. Мутация: без повторного чтения каталога после удаления — итог ok с неверным sha256.
# 17. Сбой листинга после удаления (прокси: PROPFIND отвечает 500 после первого DELETE): итог fail, ни одного куска не выгружено (список не
#     принимается за пустой); следующий запуск восстанавливает объект, sha256 совпадает. Мутация: сбой листинга как «пусто» — куски уходят.
# 18. Остатки кусков у «мелкого» объекта (WAL 6 МиБ, лежит только хвост .002 схемы 4M): прогон при 16M без state/chunk_bytes отправляет его
#     путём кусков; через накладку объект виден, sha256 совпадает. Мутация: без перевода на путь кусков — итог ok, но объект неверен.
# 14. Один долгий сбой куска повторяется тем же размером, без уменьшения и без удаления кусков; мутация «уменьшать с первого» краснеет.
#  6. Мутационная проверка: с отключённой выгрузкой кусками (BIG_PARTS=0 — один PUT на объект) тот же прогон падает с fail/network.
# Запуск: bash этот-файл (≈ 38 минут)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$here/../../.." && pwd)"
script="$root/infra/offsite/offsite-sync.sh"
restore="$root/infra/db/restore-from-offsite.sh"
image="$(sed -n 's|^[[:space:]]*image:[[:space:]]*\(rclone/rclone:[^[:space:]]*\)[[:space:]]*$|\1|p' "$root/infra/compose/prod.yml" | head -n 1)"
[[ -n "$image" ]] || { echo "FAIL: нет образа rclone в prod.yml"; exit 1; }
tmp="$(mktemp -d)"; w="$tmp/w"; mkdir -p "$w"
trap 'docker run --rm -v "$tmp:/t" --entrypoint sh "$image" -c "rm -rf /t/w" >/dev/null 2>&1 || true; rm -rf "$tmp"' EXIT
fail() { echo "FAIL: $*"; exit 1; }
LOGIN="backup@example.org"; APP_PASSWORD="fake""pass""word""test"; FOLDER="Бэкапы/прод"
in_box() { docker run --rm -v "$w:/t" --entrypoint sh "$image" -c "$1"; }
field() { jq -r ".$1" "$w/status/status.json"; }
count() { grep -c "\"event\":\"$1\"" "$tmp/out" || true; }

# Источник: базовая копия с частью 96 МиБ, её sentinel и WAL; прежний «обычный» файл на Диске (как до накладки).
in_box '
set -e
hex=000000010000000000000006; s=/t/src/pg17; d=$(date -u -d "@$(( $(date -u +%s) - 86400 ))" "+%Y-%m-%d %H:%M:%S")
mkdir -p $s/basebackups_005/base_$hex/tar_partitions $s/wal_005 /t/cfg /t/status /t/dav /t/out
dd if=/dev/urandom bs=1M count=96 of=$s/basebackups_005/base_$hex/tar_partitions/part_001.tar.zst 2>/dev/null
echo "{}" > $s/basebackups_005/base_$hex/metadata.json; echo "{\"x\":1}" > $s/basebackups_005/base_${hex}_backup_stop_sentinel.json
echo "wal-6" > $s/wal_005/$hex.zst; echo "wal-7" > $s/wal_005/000000010000000000000007.zst
find $s -type f -exec touch -d "$d" {} +
printf "{\"provider\": \"yandex\", \"login\": \"%s\", \"folder_path\": \"%s\"}" "'"$LOGIN"'" "'"$FOLDER"'" > /t/cfg/settings.json
printf "%s" "'"$APP_PASSWORD"'" > /t/cfg/yandex-password
# прежний обычный объект на Диске: WAL 6 уже лежит целым, без суффикса куска
mkdir -p "/t/dav/'"$FOLDER"'/pg17/wal_005"; cp $s/wal_005/$hex.zst "/t/dav/'"$FOLDER"'/pg17/wal_005/$hex.zst"; touch -d "2020-01-01 00:00:00" "/t/dav/'"$FOLDER"'/pg17/wal_005/$hex.zst"
'

# VLIM_KB — потолок виртуальной памяти (ловит заказ буфера не того размера:
# число без суффикса у rclone — КиБ, и «--streaming-upload-cutoff 33554433» просило 32 ГиБ, не трогая их).
# run <файл скрипта> <обрывать 1|0> [аргументы docker] — «Яндекс» на 127.0.0.1:8080; при обрывах — kill -9 на 2 с каждые 6 с.
run() {
  local sc="$1" flaky="$2"; shift 2
  docker run --rm -v "$w:/t" -v "$sc:/offsite/offsite-sync.sh:ro" -e TZ=UTC -e OFFSITE_YADISK_CHUNK_SIZE=16M -e OFFSITE_RETRIES=3 -e OFFSITE_RETRIES_SLEEP=2s -e OFFSITE_BWLIMIT=off \
    -e OFFSITE_CONFIG_SRC=/t/cfg -e OFFSITE_STATE_DIR=/t/state -e OFFSITE_SRC=/t/src/pg17 -e OFFSITE_STATUS_DST=/t/status/status.json \
    -e OFFSITE_FILE_BUCKETS= -e OFFSITE_GDRIVE_SA_FILE=/t/nokey.json -e OFFSITE_YANDEX_URL=http://127.0.0.1:8080 -e DAV_USER="$LOGIN" \
    -e DAV_PASS="$APP_PASSWORD" -e FLAKY="$flaky" -e VLIM_KB="${VLIM_KB:-}" -e DAEMON_SIM="${DAEMON_SIM:-}" -e SERVE_BW="${SERVE_BW:-10M}" "$@" --entrypoint sh "$image" -c '
      echo 0 > /t/restarts
      [ -z "$VLIM_KB" ] || ulimit -v "$VLIM_KB"
      ( while :; do
          rclone serve webdav /t/dav --addr 127.0.0.1:${DAV_PORT:-8080} --user "$DAV_USER" --pass "$DAV_PASS" --bwlimit "${SERVE_BW:-10M}" > /tmp/serve.log 2>&1 &
          p=$!
          if [ "$FLAKY" = 1 ]; then sleep 6; kill -9 $p 2>/dev/null; wait $p 2>/dev/null; echo $(( $(cat /t/restarts) + 1 )) > /t/restarts; sleep 2
          else wait $p; fi
        done ) &
      sleep 1
      rc=0
      if [ -n "$DAEMON_SIM" ]; then
        # две попытки в ОДНОМ процессе, как демон: каждая — `locked_run &` в фоновой подоболочке
        OFFSITE_LIB=1 sh -c ". /offsite/offsite-sync.sh; mkdir -p \$STATE; locked_run & wait \$! || true; locked_run & wait \$! || true" || rc=$?
      else sh /offsite/offsite-sync.sh --now || rc=$?; fi; kill %1 2>/dev/null; pkill rclone 2>/dev/null; exit $rc'
}

hex=000000010000000000000006
part="$FOLDER/pg17/basebackups_005/base_$hex/tar_partitions"
chunks() { in_box "ls '/t/dav/$part' 2>/dev/null | grep -c '^part_001.tar.zst.rclone_chunk\.[0-9]*\$' || true"; }

echo "→ 1. срок копии кончается посреди объекта: докачка по кускам между запусками"
rc=0; run "$script" 0 -e OFFSITE_RUN_TIMEOUT_S=6 > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" != 0 && "$(field result)" == fail && "$(field reason)" == timeout ]] || { tail -n 25 "$tmp/out"; cat "$w/status/status.json"; fail "срок копии: ждали fail/timeout"; }
done1="$(count offsite_part_done)"; n1="$(chunks)"
(( done1 >= 1 && done1 < 6 && n1 == done1 )) || fail "после срока должно лежать 1–4 куска, лежит $n1 (событий $done1)"
in_box "ls '/t/dav/$part' | grep -q '^part_001.tar.zst.rclone_chunk.001\$'" && fail "первый кусок лёг раньше последних (порядок записи)" || true
echo "   за первый запуск куски: $done1"

echo "→ 2. обрывы связи: докачка доходит до конца, лежащие куски не перезаливаются"
run "$script" 1 > "$tmp/out" 2>&1 || { tail -n 30 "$tmp/out"; fail "копия с обрывами связи не дошла до конца"; }
[[ "$(field result)" == ok ]] || { cat "$w/status/status.json"; fail "итог не ok"; }
(( $(cat "$w/restarts") >= 1 )) || fail "сервер не обрывался во время копии — тест ничего не доказывает"
done2="$(count offsite_part_done)"; retries="$(count offsite_part_retry)"
(( done1 + done2 == 6 )) || fail "куски выгружены не по разу: $done1 + $done2, ждали 6 в сумме"
[[ "$(chunks)" == 6 ]] || { in_box "ls -la '/t/dav/$part'"; fail "ждали 6 кусков по 16 МиБ"; }
in_box "ls '/t/dav/$part' | grep -E '_[a-z0-9]{6}\$'" && fail "на «Диске» остались временные куски" || true
echo "   куски второго запуска: $done2, повторов куска на уровне скрипта: $retries, обрывов сервера: $(cat "$w/restarts")"

echo "→ 3. прежний обычный файл цел, повтор ничего не выгружает"
old="$FOLDER/pg17/wal_005/$hex.zst"
in_box "[ -s '/t/dav/$old' ] && [ \"\$(stat -c %Y '/t/dav/$old')\" = \"\$(date -u -d '2020-01-01 00:00:00' +%s)\" ]" || fail "прежний обычный файл перезалит или удалён"
! in_box "ls '/t/dav/$FOLDER/pg17/wal_005' | grep -q '^$hex.zst.rclone_chunk'" || fail "прежний файл продублирован кусками"
run "$script" 0 > "$tmp/out" 2>&1 || { tail -n 30 "$tmp/out"; fail "повтор копии"; }
grep '"offsite_sync_finished"' "$tmp/out" | jq -e '.copied_files == 0' >/dev/null || fail "повтор выгрузил объекты заново"
(( $(count offsite_part_done) == 0 )) || fail "повтор выгрузил куски заново"

echo "→ 4. круг: копия с Диска через накладку совпадает с источником; удаление убирает все куски"
grep -q 'RCLONE_CONFIG_YADISKC_TYPE=chunker' "$restore" && grep -q 'src="yadiskc:' "$restore" || fail "restore-from-offsite.sh читает Диск не через накладку"
docker run --rm -v "$w:/t" -e DAV_PASS="$APP_PASSWORD" --entrypoint sh "$image" -c '
  rclone serve webdav /t/dav --addr 127.0.0.1:8080 --user "'"$LOGIN"'" --pass "$DAV_PASS" > /tmp/serve.log 2>&1 &
  sleep 1
  export RCLONE_CONFIG_YADISK_TYPE=webdav RCLONE_CONFIG_YADISK_VENDOR=other RCLONE_CONFIG_YADISK_URL=http://127.0.0.1:8080 RCLONE_CONFIG_YADISK_USER="'"$LOGIN"'" RCLONE_CONFIG_YADISK_PASS="$(rclone obscure "$DAV_PASS")"
  export RCLONE_CONFIG_YADISKC_TYPE=chunker RCLONE_CONFIG_YADISKC_REMOTE=yadisk: RCLONE_CONFIG_YADISKC_HASH_TYPE=none RCLONE_CONFIG_YADISKC_META_FORMAT=none
  rclone copy "yadiskc:'"$FOLDER"'/pg17" /t/out/pg17 --transfers 4 --log-level NOTICE 2>&1 | grep -v "Config file"
  cd /t/src/pg17 && find . -type f | sort | xargs sha256sum > /t/sum.src
  cd /t/out/pg17 && find . -type f | sort | xargs sha256sum > /t/sum.out
  cmp /t/sum.src /t/sum.out && echo "   $(wc -l < /t/sum.out) файлов совпали по sha256"
  rclone delete "yadiskc:'"$FOLDER"'/pg17" --files-from-raw /dev/stdin <<EOT 2>&1 | grep -v "Config file"
basebackups_005/base_'"$hex"'/tar_partitions/part_001.tar.zst
EOT
  ! ls "/t/dav/'"$part"'" | grep -q rclone_chunk' || fail "восстановленное с Диска не совпало с источником или удаление оставило куски"

echo "→ 5. память как у небольшого VPS (ulimit -v 8 ГиБ): куски 16M и 32M; мусор рядом с объектом"
mkdir_dst() { in_box "rm -rf /t/dav/* /t/state /t/status/*; mkdir -p '/t/dav/$part'"; }
for cs in 16M 32M; do
  mkdir_dst
  # обрывок: обычный файл с именем объекта другого размера + лишний кусок сверх нужного числа
  in_box "head -c 5000000 /dev/zero > '/t/dav/$part/part_001.tar.zst'; head -c 1000 /dev/zero > '/t/dav/$part/part_001.tar.zst.rclone_chunk.009'"
  rc=0; VLIM_KB=8388608 run "$script" 0 -e OFFSITE_YADISK_CHUNK_SIZE="$cs" > "$tmp/out" 2>&1 || rc=$?
  [[ "$rc" == 0 && "$(field result)" == ok ]] || { tail -n 30 "$tmp/out"; fail "кусок $cs не выгружен при 8 ГиБ виртуальной памяти"; }
  in_box "[ ! -e '/t/dav/$part/part_001.tar.zst' ] && [ ! -e '/t/dav/$part/part_001.tar.zst.rclone_chunk.009' ]" || fail "мусор рядом с объектом не убран ($cs)"
  in_box "[ \"\$(cat '/t/dav/$part'/part_001.tar.zst.rclone_chunk.* | wc -c)\" = $((96 * 1048576)) ]" || fail "размер кусков не сошёлся ($cs)"
  echo "   $cs: ok"
done
echo "→ 5б. мутация: без суффикса B (число = КиБ) куски не уходят при том же потолке"
mkdir_dst
sed 's/YA_CHUNK_BYTES + 1))B"/YA_CHUNK_BYTES + 1))"/' "$script" > "$tmp/mutant-cutoff.sh"
cmp -s "$script" "$tmp/mutant-cutoff.sh" && fail "мутация суффикса не применилась"
rc=0; VLIM_KB=8388608 run "$tmp/mutant-cutoff.sh" 0 -e OFFSITE_YADISK_CHUNK_SIZE=32M > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" != 0 && "$(field result)" == fail ]] || { tail -n 20 "$tmp/out"; fail "без суффикса B копия прошла — тест не ловит неверную единицу"; }
echo "   без суффикса: $(field result)"

echo "→ 6. мутация: без выгрузки кусками (один PUT на объект) копия не проходит"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
sed 's/PUT_DST="yadisk:${DST#yadiskc:}"; BIG_PARTS=1/PUT_DST="yadisk:${DST#yadiskc:}"; BIG_PARTS=0/' "$script" > "$tmp/mutant.sh"
cmp -s "$script" "$tmp/mutant.sh" && fail "мутация не применилась"
rc=0; run "$tmp/mutant.sh" 1 > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" != 0 && "$(field result)" == fail ]] || { tail -n 20 "$tmp/out"; fail "без кусков копия прошла — тест не ловит отсутствие выгрузки кусками"; }
echo "   без кусков: $(field result)/$(field reason)"

echo "→ 7. медленная связь: попытка куска ограничена сроком, причина видна в событии и статусе"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
# размер куска уже 1M (дальше адаптивное уменьшение не идёт): сценарий проверяет срок попытки, а не уменьшение
in_box 'mkdir -p /t/state; echo 1048576 > /t/state/chunk_bytes'
t0=$(date +%s); rc=0
SERVE_BW=20k run "$script" 0 -e OFFSITE_PART_TIMEOUT_S=4 -e OFFSITE_RETRIES=2 > "$tmp/out" 2>&1 || rc=$?
el=$(( $(date +%s) - t0 ))
[[ "$rc" != 0 && "$(field result)" == fail && "$(field reason)" == network ]] || { tail -n 25 "$tmp/out"; cat "$w/status/status.json"; fail "медленная связь: ждали fail/network"; }
# сервер ещё вычитывает оборванную загрузку на своих 20 КБ/с, поэтому листинг после обрыва медленный: запас по времени большой, но без срока одна попытка — 13 минут
(( el < 300 )) || fail "две попытки заняли $el с — срок попытки не работает"
grep '"offsite_part_retry"' "$tmp/out" | head -n 1 | jq -e '.seconds >= 4 and (.error | contains("по сроку"))' >/dev/null || { grep offsite_part_retry "$tmp/out"; fail "в offsite_part_retry нет seconds/error"; }
field detail | grep -q 'последняя ошибка' || { cat "$w/status/status.json"; fail "в статусе нет последней ошибки"; }
echo "   две попытки за $el с: $(field reason)"

echo "→ 7б. мутация: без срока попытки копия за 330 с не кончается"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
in_box 'mkdir -p /t/state; echo 1048576 > /t/state/chunk_bytes'
sed -e 's/timeout -k 5 "$PART_TIMEOUT_S" rclone/rclone/' -e 's/--timeout "$((PART_TIMEOUT_S + 30))s"/--timeout 5m/' "$script" > "$tmp/mutant-timeout.sh"
cmp -s "$script" "$tmp/mutant-timeout.sh" && fail "мутация срока не применилась"
rc=0; SERVE_BW=20k timeout 330 bash -c "$(declare -f run); w='$w'; image='$image'; LOGIN='$LOGIN'; APP_PASSWORD='$APP_PASSWORD'; run '$tmp/mutant-timeout.sh' 0 --name offsite-slow-mutant -e OFFSITE_PART_TIMEOUT_S=4 -e OFFSITE_RETRIES=2" > "$tmp/out" 2>&1 || rc=$?
docker rm -f offsite-slow-mutant >/dev/null 2>&1 || true
[[ "$rc" == 124 ]] || { tail -n 15 "$tmp/out"; fail "без срока попытка закончилась (rc=$rc) — тест не ловит отсутствие срока"; }
echo "   без срока: копия не кончилась за 330 с"

echo "→ 8. «Диск» отвечает на PUT позже ожидания rclone: кусок доходит, причина видна, поздний кусок принимается"
proxy_py="$here/offsite-slow-proxy.py"; proxy_pid=""
stop_proxy() { [[ -z "$proxy_pid" ]] || kill "$proxy_pid" 2>/dev/null || true; proxy_pid=""; }
trap 'stop_proxy; docker run --rm -v "$tmp:/t" --entrypoint sh "$image" -c "rm -rf /t/w" >/dev/null 2>&1 || true; rm -rf "$tmp"' EXIT
slow_run() { # <файл скрипта> <задержка ответа, с> [аргументы docker]
  local sc="$1" delay="$2"; shift 2
  python3 "$proxy_py" 18081 18080 "$delay" ${PROXY_CUT:-} & proxy_pid=$!
  sleep 1
  local rc=0
  run "$sc" 0 --network host -e DAV_PORT=18080 -e OFFSITE_YANDEX_URL=http://127.0.0.1:18081 "$@" || rc=$?
  stop_proxy
  return "$rc"
}
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
# ожидание ответа 12 с дольше «прежних» 5 (мутация ниже подменяет ожидание ответа на 5 с), срок попытки 90 с
rc=0; slow_run "$script" 12 -e OFFSITE_PART_TIMEOUT_S=90 -e OFFSITE_RETRIES=2 > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" == 0 && "$(field result)" == ok ]] || { tail -n 30 "$tmp/out"; cat "$w/status/status.json"; fail "кусок с поздним ответом не принят"; }
(( $(count offsite_part_done) == 6 && $(count offsite_part_retry) == 0 )) || fail "куски с ответом через 12 с ушли с повторами"
echo "   6 кусков, ответ на PUT через 12 с, повторов нет"

echo "→ 8б. мутация: короткое ожидание ответа (как прежние 5 минут) — копия не доходит, причина в событии"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
sed 's/--timeout "$((PART_TIMEOUT_S + 30))s"/--timeout 5s/' "$script" > "$tmp/mutant-resp.sh"
cmp -s "$script" "$tmp/mutant-resp.sh" && fail "мутация ожидания ответа не применилась"
rc=0; slow_run "$tmp/mutant-resp.sh" 12 -e OFFSITE_PART_TIMEOUT_S=90 -e OFFSITE_RETRIES=2 > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" != 0 && "$(field result)" == fail ]] || { tail -n 20 "$tmp/out"; fail "с коротким ожиданием ответа копия прошла — тест не ловит причину"; }
grep '"offsite_part_retry"' "$tmp/out" | jq -e '.error | test("awaiting response headers|timeout")' >/dev/null || { grep offsite_part_retry "$tmp/out"; fail "причина rclone не попала в offsite_part_retry"; }
[[ "$(field reason)" == network ]] || fail "timeout awaiting response headers не распознан как network: $(field reason)"
echo "   без ожидания: $(field result)/$(field reason)"

echo "→ 8в. ответ позже срока попытки, но кусок уже лёг целиком: принимается, не удаляется"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
rc=0; slow_run "$script" 40 -e OFFSITE_PART_TIMEOUT_S=8 -e OFFSITE_RETRIES=2 > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" == 0 && "$(field result)" == ok ]] || { tail -n 30 "$tmp/out"; cat "$w/status/status.json"; fail "поздно лёгший кусок не принят"; }
(( $(count offsite_part_late) == 6 && $(count offsite_part_retry) == 0 )) || fail "ждали 6 принятых поздно кусков без повторов"
echo "   поздно принятых кусков: $(count offsite_part_late)"

echo "→ 8г. мутация: кусок после обрыва удаляется без проверки размера — копия не доходит"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
sed 's/if \[ "\$(timeout -k 2 60 rclone lsf .*= "\$b_cnt" \]; then$/if false; then/' "$script" > "$tmp/mutant-late.sh"
cmp -s "$script" "$tmp/mutant-late.sh" && fail "мутация проверки размера не применилась"
rc=0; slow_run "$tmp/mutant-late.sh" 40 -e OFFSITE_PART_TIMEOUT_S=8 -e OFFSITE_RETRIES=2 > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" != 0 && "$(field result)" == fail ]] || { tail -n 20 "$tmp/out"; fail "без проверки размера копия прошла — тест не ловит удаление дошедшего куска"; }
echo "   без проверки: $(field result)/$(field reason)"

echo "→ 9. медленный «Диск»: кусок 16M не успевает за срок, размер уменьшается, сохраняется, копия доходит"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
t0=$(date +%s); rc=0
PROXY_CUT=10000000 slow_run "$script" 4 -e OFFSITE_PART_TIMEOUT_S=60 -e OFFSITE_CHUNK_SHRINK_AFTER_S=3 -e OFFSITE_RETRIES=3 > "$tmp/out" 2>&1 || rc=$?
el=$(( $(date +%s) - t0 ))
[[ "$rc" == 0 && "$(field result)" == ok ]] || { tail -n 30 "$tmp/out"; cat "$w/status/status.json"; fail "уменьшение куска: копия не дошла"; }
grep '"offsite_chunk_shrunk"' "$tmp/out" | head -n 1 | jq -e '.from == 16777216 and .to == 8388608 and .seconds >= 1' >/dev/null || { grep -E 'offsite_(chunk|part)' "$tmp/out"; fail "нет offsite_chunk_shrunk 16M→8M"; }
saved="$(in_box 'cat /t/state/chunk_bytes')"; (( saved >= 1048576 && saved <= 8388608 )) || fail "размер не сохранён: $saved"
# объект через накладку (как читает restore) совпадает с источником
overlay_check() { # [путь объекта; по умолчанию часть базовой копии 06]
  docker run --rm -v "$w:/t" -e DAV_PASS="$APP_PASSWORD" -e OBJ="${1:-}" --entrypoint sh "$image" -c '
    rclone serve webdav /t/dav --addr 127.0.0.1:8080 --user "'"$LOGIN"'" --pass "$DAV_PASS" > /tmp/serve.log 2>&1 &
    sleep 1
    export RCLONE_CONFIG_YADISK_TYPE=webdav RCLONE_CONFIG_YADISK_VENDOR=other RCLONE_CONFIG_YADISK_URL=http://127.0.0.1:8080 RCLONE_CONFIG_YADISK_USER="'"$LOGIN"'" RCLONE_CONFIG_YADISK_PASS="$(rclone obscure "$DAV_PASS")"
    export RCLONE_CONFIG_YADISKC_TYPE=chunker RCLONE_CONFIG_YADISKC_REMOTE=yadisk: RCLONE_CONFIG_YADISKC_HASH_TYPE=none RCLONE_CONFIG_YADISKC_META_FORMAT=none
    o="${OBJ:-basebackups_005/base_'"$hex"'/tar_partitions/part_001.tar.zst}"
    a=$(rclone cat "yadiskc:'"$FOLDER"'/pg17/$o" 2>/dev/null | sha256sum | cut -d" " -f1); b=$(sha256sum "/t/src/pg17/$o" | cut -d" " -f1)
    [ -n "$a" ] && [ "$a" = "$b" ]'
}
overlay_check || fail "объект через накладку не совпал с источником (sha256)"
echo "   ok за $el с, размер сохранён: $saved"
echo "   следующий запуск использует сохранённый размер"
in_box "rm -rf /t/dav/$FOLDER/pg17/basebackups_005 /t/status/*"
SERVE_BW=10M run "$script" 0 > "$tmp/out" 2>&1 || { tail -n 20 "$tmp/out"; fail "запуск с сохранённым размером"; }
(( $(count offsite_chunk_shrunk) == 0 )) || fail "лишнее уменьшение при быстром канале"
n=$(chunks); (( n == 96 * 1048576 / saved )) || fail "куски не размера $saved: их $n"
overlay_check || fail "после запуска с сохранённым размером sha256 не совпал"
in_box "rm -f /t/state/chunk_bytes; rm -rf /t/dav/$FOLDER/pg17/basebackups_005 /t/status/*"
run "$script" 0 > "$tmp/out" 2>&1 || fail "запуск после сброса размера"
[[ "$(chunks)" == 6 ]] || fail "после удаления state/chunk_bytes куски должны быть по 16M"
echo "   куски по $saved Б; после удаления файла — снова 16M"

echo "→ 9б. мутация: без уменьшения куска копия на медленном «Диске» не доходит"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
sed 's/"\$b_long" -ge 2/"$b_long" -ge 99/' "$script" > "$tmp/mutant-shrink.sh"
cmp -s "$script" "$tmp/mutant-shrink.sh" && fail "мутация уменьшения не применилась"
rc=0; PROXY_CUT=10000000 slow_run "$tmp/mutant-shrink.sh" 4 -e OFFSITE_PART_TIMEOUT_S=60 -e OFFSITE_CHUNK_SHRINK_AFTER_S=3 -e OFFSITE_RETRIES=2 > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" != 0 && "$(field result)" == fail ]] || { tail -n 20 "$tmp/out"; fail "без уменьшения копия прошла — тест не ловит отсутствие уменьшения"; }
echo "   без уменьшения: $(field result)/$(field reason)"

echo "→ 10. охрана смены размера: куски другого размера убираются перед выгрузкой, склейки нет"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
foreign() { in_box "mkdir -p '/t/dav/$part'; for i in 1 2 3 4 5; do head -c 8388608 /dev/zero > \"/t/dav/$part/part_001.tar.zst.rclone_chunk.\$(printf %03d \$i)\"; done"; }
foreign
rc=0; run "$script" 0 -e OFFSITE_RUN_TIMEOUT_S=3 > "$tmp/out" 2>&1 || rc=$?
bad="$(in_box "cd '/t/dav/$part' && for f in part_001.tar.zst.rclone_chunk.*; do [ -e \$f ] || continue; s=\$(stat -c %s \$f); [ \$s = 16777216 ] || echo \$f; done")"
[[ -z "$bad" ]] || fail "куски прежнего размера остались на Диске: $bad"
run "$script" 0 > "$tmp/out" 2>&1 || { tail -n 20 "$tmp/out"; fail "полный запуск после охраны"; }
[[ "$(field result)" == ok && "$(chunks)" == 6 ]] || fail "после охраны ждали ok и 6 кусков"
overlay_check || fail "после охраны sha256 объекта не совпал"
echo "   куски другого размера убраны, sha256 совпал"

echo "→ 10б. мутация: без охраны куски прежнего размера остаются"
in_box 'rm -rf /t/dav/* /t/state /t/status/*'
foreign
sed 's/if (force || ($1 + 0) != want) mixed = 1/if (0) mixed = 1/' "$script" > "$tmp/mutant-guard.sh"
cmp -s "$script" "$tmp/mutant-guard.sh" && fail "мутация охраны не применилась"
rc=0; run "$tmp/mutant-guard.sh" 0 -e OFFSITE_RUN_TIMEOUT_S=3 > "$tmp/out" 2>&1 || rc=$?
bad="$(in_box "cd '/t/dav/$part' && for f in part_001.tar.zst.rclone_chunk.*; do [ -e \$f ] || continue; s=\$(stat -c %s \$f); [ \$s = 16777216 ] || echo \$f; done")"
[[ -n "$bad" ]] || fail "без охраны куски другого размера тоже убраны — тест не ловит отсутствие охраны"
echo "   без охраны чужих кусков осталось: $(echo "$bad" | wc -l)"

# --- сценарии 11–14: объект 88 МиБ (5×16M + 8M); «Диск» 10 МБ-порог прокси ---------------------------------------------------------------
obj="basebackups_005/base_$hex/tar_partitions/part_001.tar.zst"
in_box "truncate -s 88M '/t/src/pg17/$obj'"
cutargs="-e OFFSITE_PART_TIMEOUT_S=60 -e OFFSITE_CHUNK_SHRINK_AFTER_S=3 -e OFFSITE_RETRIES=3"
reset() { in_box 'rm -rf /t/dav/* /t/state /t/status/*'; }

echo "→ 11. хвост 8M уже лёг, затем уменьшение: куски убираются все, склейки схем нет"
reset
rc=0; PROXY_CUT=10000000 slow_run "$script" 4 $cutargs > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" == 0 && "$(field result)" == ok ]] || { tail -n 30 "$tmp/out"; fail "88 МиБ: копия не дошла"; }
(( $(count offsite_chunk_shrunk) >= 1 )) || fail "нет уменьшения куска"
overlay_check || fail "88 МиБ: sha256 через накладку не совпал (склейка схем)"
echo "   ok, sha256 совпал"
echo "→ 11б. мутация: без полного сброса куски двух схем склеиваются"
reset
sed -e 's/^        drop_chunks "\$b_dir" "\$b_name" "\$2" || return 1$/        :/' -e 's/|| b_force=1$/|| b_force=0/' "$script" > "$tmp/mutant-glue.sh"
cmp -s "$script" "$tmp/mutant-glue.sh" && fail "мутация полного сброса не применилась"
rc=0; PROXY_CUT=10000000 slow_run "$tmp/mutant-glue.sh" 4 $cutargs > "$tmp/out" 2>&1 || rc=$?
if [[ "$rc" == 0 && "$(field result)" == ok ]] && overlay_check; then fail "без полного сброса объект остался верным — тест не ловит склейку схем"; fi
echo "   без сброса: rc=$rc, объект неверный или не принят"

echo "→ 12. между запусками: куски записаны другим размером (метка) — убираются все"
reset
in_box "mkdir -p '/t/dav/$part' /t/state; head -c 8388608 /dev/zero > '/t/dav/$part/part_001.tar.zst.rclone_chunk.006'; mkdir -p /t/state/chunks; echo 16777216 > /t/state/chunks/\$(printf %s '$obj' | sha256sum | cut -c1-32); echo 8388608 > /t/state/chunk_bytes"
run "$script" 0 > "$tmp/out" 2>&1 || { tail -n 20 "$tmp/out"; fail "запуск с чужой меткой"; }
overlay_check || fail "чужой кусок остался в объекте (sha256)"
echo "   чужой кусок убран, sha256 совпал"
echo "→ 12б. мутация: без метки размера записи кусок попадает в объект"
reset
in_box "mkdir -p '/t/dav/$part' /t/state; head -c 8388608 /dev/zero > '/t/dav/$part/part_001.tar.zst.rclone_chunk.006'; mkdir -p /t/state/chunks; echo 16777216 > /t/state/chunks/\$(printf %s '$obj' | sha256sum | cut -c1-32); echo 8388608 > /t/state/chunk_bytes"
sed -e 's/|| b_force=1$/|| b_force=0/' -e 's/if (force || (\$1 + 0) != want) mixed = 1/if ((\$1 + 0) != want) mixed = 1/' "$script" > "$tmp/mutant-mark.sh"
cmp -s "$script" "$tmp/mutant-mark.sh" && fail "мутация метки не применилась"
rc=0; run "$tmp/mutant-mark.sh" 0 > "$tmp/out" 2>&1 || rc=$?
if overlay_check; then fail "без метки объект остался верным — тест не ловит чужой кусок равного размера"; fi
echo "   без метки: sha256 не совпал"

echo "→ 13. демон: вторая попытка в том же процессе пишет сохранённым размером и не стирает лежащее"
reset
rc=0; DAEMON_SIM=1 PROXY_CUT=10000000 slow_run "$script" 4 $cutargs -e OFFSITE_RUN_TIMEOUT_S=40 > "$tmp/out" 2>&1 || rc=$?
(( $(count offsite_sync_started) == 2 )) || { grep -o "\"event\":\"[a-z_]*\"" "$tmp/out" | uniq -c; grep -v "^{" "$tmp/out" | tail -n 8; fail "ждали две попытки в одном процессе"; }
[[ "$(field result)" == ok ]] || { grep -E 'offsite_(chunk|part)|finished' "$tmp/out" | tail -n 30; cat "$w/status/status.json"; fail "после двух попыток итог не ok"; }
d11="$(grep -c '"offsite_part_done".*"of":11' "$tmp/out" || true)"; d6="$(grep -c '"offsite_part_done".*"of":6' "$tmp/out" || true)"
(( d11 == 11 && d6 <= 1 )) || { grep -E 'offsite_(chunk|part_done)|started' "$tmp/out" | tail -n 30; fail "куски выгружены не по разу или вторая попытка шла старым размером (of:11=$d11, of:6=$d6)"; }
overlay_check || fail "после двух попыток sha256 не совпал"
echo "   11 кусков по 8M выгружены по одному разу, до уменьшения — $d6"
echo "→ 13б. мутация: без чтения chunk_bytes в начале попытки вторая идёт прежним размером"
reset
# top-level вызов оставляем (процесс читает файл при старте), убираем только вызов в run_once
python3 - "$script" "$tmp/mutant-reread.sh" <<'PYEOF'
import sys
s = open(sys.argv[1]).read()
a = "run_once() {\n  apply_saved_chunk\n"
assert a in s
open(sys.argv[2], "w").write(s.replace(a, "run_once() {\n", 1))
PYEOF
rc=0; DAEMON_SIM=1 PROXY_CUT=10000000 slow_run "$tmp/mutant-reread.sh" 4 $cutargs -e OFFSITE_RUN_TIMEOUT_S=40 > "$tmp/out" 2>&1 || rc=$?
d11="$(grep -c '"offsite_part_done".*"of":11' "$tmp/out" || true)"; d6="$(grep -c '"offsite_part_done".*"of":6' "$tmp/out" || true)"
(( d11 == 11 && d6 <= 1 )) && fail "без чтения в начале попытки вторая попытка тоже шла 8M — тест не ловит демонов"
echo "   без чтения: of:11=$d11, of:6=$d6"

echo "→ 14. один долгий сбой: тот же размер, ничего не удаляется"
reset
rc=0; PROXY_CUT="10000000 1" slow_run "$script" 4 $cutargs > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" == 0 && "$(field result)" == ok ]] || { tail -n 20 "$tmp/out"; fail "один долгий сбой: копия не дошла"; }
(( $(count offsite_chunk_shrunk) == 0 && $(count offsite_part_retry) == 1 && $(count offsite_part_done) == 6 )) || { grep -E 'offsite_(chunk|part)' "$tmp/out"; fail "один долгий сбой привёл к уменьшению или перезаливке кусков"; }
overlay_check || fail "sha256 после одного сбоя"
echo "   один повтор куска 5, без уменьшения, 6 кусков выгружены по разу"
echo "→ 14б. мутация: уменьшение с первого долгого сбоя"
reset
sed 's/"\$b_long" -ge 2/"$b_long" -ge 1/' "$script" > "$tmp/mutant-first.sh"
cmp -s "$script" "$tmp/mutant-first.sh" && fail "мутация первого сбоя не применилась"
rc=0; PROXY_CUT="10000000 1" slow_run "$tmp/mutant-first.sh" 4 $cutargs > "$tmp/out" 2>&1 || rc=$?
(( $(count offsite_chunk_shrunk) >= 1 )) || fail "с первого сбоя уменьшения нет — тест не ловит лишнее уменьшение"
echo "   с первого сбоя: уменьшений $(count offsite_chunk_shrunk)"

echo "→ 15. два объекта: метка у каждого своя, хвост прежней схемы не склеивается"
reset
objA="$obj"; objB="basebackups_005/base_000000010000000000000005/tar_partitions/part_001.tar.zst"
mkB() { # объект B: 40 МиБ (2×16M + 8M), база 05 — в списке раньше A (06)
  local ts=$(( $(date -u +%s) - 86400 ))
  in_box "set -e; s=/t/src/pg17; mkdir -p \$s/basebackups_005/base_000000010000000000000005/tar_partitions; cp /t/bseed \$s/$objB; echo '{}' > \$s/basebackups_005/base_000000010000000000000005_backup_stop_sentinel.json; touch -d @$ts \$s/$objB \$s/basebackups_005/base_000000010000000000000005_backup_stop_sentinel.json"
}
rmB() { in_box "rm -rf /t/src/pg17/basebackups_005/base_000000010000000000000005 /t/src/pg17/basebackups_005/base_000000010000000000000005_backup_stop_sentinel.json"; }
hexA=000000010000000000000006
hideA() { in_box "mkdir -p /t/hide; mv /t/src/pg17/basebackups_005/base_$hexA /t/src/pg17/basebackups_005/base_${hexA}_backup_stop_sentinel.json /t/hide/"; }
showA() { in_box "mv /t/hide/base_$hexA /t/hide/base_${hexA}_backup_stop_sentinel.json /t/src/pg17/basebackups_005/ && rmdir /t/hide"; }
two_objects() { # <файл скрипта>: 1) только A, без уменьшения — лёг хвост 8M; 2) только B — уменьшение до 8M; 3) снова A при 8M
  rmB; reset
  in_box "head -c 41943040 '/t/src/pg17/$objA' > /t/bseed"
  PROXY_CUT=10000000 slow_run "$1" 4 -e OFFSITE_PART_TIMEOUT_S=60 -e OFFSITE_CHUNK_SHRINK_AFTER_S=600 -e OFFSITE_RETRIES=2 > "$tmp/out1" 2>&1 || true
  [[ "$(field result)" == fail ]] || fail "запуск 1: ждали сбой, объект A частично"
  hideA; mkB
  PROXY_CUT=10000000 slow_run "$1" 4 $cutargs > "$tmp/out2" 2>&1 || true
  (( $(grep -c '"offsite_chunk_shrunk"' "$tmp/out2" || true) >= 1 )) || { tail -n 20 "$tmp/out2"; fail "объект B не уменьшил размер"; }
  showA
  rc2=0; PROXY_CUT=10000000 slow_run "$1" 4 $cutargs > "$tmp/out" 2>&1 || rc2=$?
}
two_objects "$script"
[[ "$rc2" == 0 && "$(field result)" == ok ]] || { tail -n 20 "$tmp/out"; fail "два объекта: копия не дошла"; }
overlay_check "$objA" || fail "объект A: sha256 не совпал"
overlay_check "$objB" || fail "объект B: sha256 не совпал"
echo "   оба объекта: sha256 совпал"
echo "→ 15б. мутация: общая метка вместо метки объекта — A склеен неверно"
sed -e 's|^  b_mf="\$(chunk_mark_file "\$b_p")"$|  b_mf="$STATE/chunks/global"|' -e 's|rm -f "\$b_mf"|:|' -e 's|rm -f "\$(chunk_mark_file "\$b_p")"|:|' "$script" > "$tmp/mutant-global.sh"
cmp -s "$script" "$tmp/mutant-global.sh" && fail "мутация общей метки не применилась"
two_objects "$tmp/mutant-global.sh"
if [[ "$rc2" == 0 && "$(field result)" == ok ]] && overlay_check "$objA" && overlay_check "$objB"; then fail "с общей меткой оба объекта верны — тест не ловит перекрёстную склейку"; fi
echo "   общая метка: A или B неверен (rc=$rc2, $(field result))"
rmB

echo "→ 16. сбой DELETE: очистка не принимается на веру, итог fail; следующий запуск с рабочим DELETE верен"
seed16() { reset; in_box "mkdir -p '/t/dav/$part' /t/state/chunks; tail -c 8388608 '/t/src/pg17/$obj' > '/t/dav/$part/part_001.tar.zst.rclone_chunk.006'; echo 16777216 > /t/state/chunks/\$(printf %s '$obj' | sha256sum | cut -c1-32); echo 8388608 > /t/state/chunk_bytes"; }
seed16
rc=0; PROXY_DROP_DELETE=1 slow_run "$script" 0 -e OFFSITE_RETRIES=2 -e OFFSITE_RETRIES_SLEEP=1s > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" != 0 && "$(field result)" == fail ]] || { tail -n 20 "$tmp/out"; fail "сбой DELETE: ждали fail"; }
(( $(count offsite_part_done) == 0 )) || fail "при сбое очистки куски всё же выгружались"
run "$script" 0 > "$tmp/out" 2>&1 || { tail -n 20 "$tmp/out"; fail "следующий запуск с рабочим DELETE"; }
[[ "$(field result)" == ok ]] && overlay_check || fail "после рабочего DELETE sha256 не совпал"
echo "   fail при сбое DELETE; следующий запуск: sha256 совпал"
echo "→ 16б. мутация: без повторной проверки после удаления копия принимается неверной"
seed16
sed 's/^chunks_gone() { # .*$/chunks_gone() { return 0 #/' "$script" > "$tmp/mutant-failopen.sh"
cmp -s "$script" "$tmp/mutant-failopen.sh" && fail "мутация сбоя очистки не применилась"
rc=0; PROXY_DROP_DELETE=1 slow_run "$tmp/mutant-failopen.sh" 0 -e OFFSITE_RETRIES=2 -e OFFSITE_RETRIES_SLEEP=1s > "$tmp/out" 2>&1 || rc=$?
if [[ "$rc" == 0 && "$(field result)" == ok ]] && overlay_check; then fail "мутация дала верный объект"; fi
[[ "$rc" == 0 && "$(field result)" == ok ]] || fail "мутация не воспроизводит принятие неверной копии (rc=$rc, $(field result))"
echo "   без проверки: итог ok, но sha256 неверен"

echo "→ 17. сбой листинга после удаления: ничего не выгружается, следующий запуск восстанавливает объект"
seed16
rc=0; PROXY_LIST_FAIL_AFTER_DELETE=1 slow_run "$script" 0 -e OFFSITE_RETRIES=2 -e OFFSITE_RETRIES_SLEEP=1s > "$tmp/out" 2>&1 || rc=$?
[[ "$rc" != 0 && "$(field result)" == fail ]] || { tail -n 20 "$tmp/out"; fail "сбой листинга: ждали fail"; }
left="$(in_box "ls '/t/dav/$part' 2>/dev/null | grep -c rclone_chunk || true")"
[[ "$left" == 0 ]] || fail "при сбое листинга на Диске лежат куски ($left): очистка принята без проверки"
run "$script" 0 > "$tmp/out" 2>&1 || { tail -n 20 "$tmp/out"; fail "следующий запуск после сбоя листинга"; }
[[ "$(field result)" == ok ]] && overlay_check || fail "после сбоя листинга sha256 не совпал"
echo "   fail, кусков нет; следующий запуск: sha256 совпал"
echo "→ 17б. мутация: сбой листинга принимается за пустой список"
seed16
sed 's/if \[ "\$sl_rc" -ne 0 \] \&\& \[ "\$sl_rc" -ne 3 \]; then return 1; fi/:/' "$script" > "$tmp/mutant-ls.sh"
cmp -s "$script" "$tmp/mutant-ls.sh" && fail "мутация листинга не применилась"
rc=0; PROXY_LIST_FAIL_AFTER_DELETE=1 slow_run "$tmp/mutant-ls.sh" 0 -e OFFSITE_RETRIES=2 -e OFFSITE_RETRIES_SLEEP=1s > "$tmp/out" 2>&1 || rc=$?
left="$(in_box "ls '/t/dav/$part' 2>/dev/null | grep -c rclone_chunk || true")"
(( left > 0 )) || fail "с листингом «как пусто» куски не ушли — тест не ловит мутацию"
echo "   без проверки: на Диск ушло кусков $left при сбойном листинге"

echo "→ 18. остатки кусков у мелкого объекта (WAL 6 МиБ, лежит хвост схемы 4M): путь кусков, объект виден и верен"
walo="wal_005/000000010000000000000007.zst"
in_box "dd if=/dev/urandom bs=1M count=6 of='/t/src/pg17/$walo' 2>/dev/null; touch -d @$(( $(date -u +%s) - 86400 )) '/t/src/pg17/$walo'"
seed18() { reset; in_box "D='/t/dav/$FOLDER/pg17/wal_005'; mkdir -p \$D; tail -c 2097152 '/t/src/pg17/$walo' > \$D/000000010000000000000007.zst.rclone_chunk.002"; }
seed18
run "$script" 0 > "$tmp/out" 2>&1 || { tail -n 20 "$tmp/out"; fail "WAL с остатками кусков: копия не дошла"; }
[[ "$(field result)" == ok ]] || fail "WAL с остатками кусков: итог не ok"
overlay_check "$walo" || fail "WAL с остатками кусков: через накладку невиден или sha256 не совпал"
echo "   WAL виден через накладку, sha256 совпал"
echo "→ 18б. мутация: без перевода на путь кусков объект остаётся неверным при итоге ok"
seed18
sed 's/chunked_to_big "\$cl" "\$1.big" "\$2" || return \$?/:/' "$script" > "$tmp/mutant-grow.sh"
cmp -s "$script" "$tmp/mutant-grow.sh" && fail "мутация перевода не применилась"
rc=0; run "$tmp/mutant-grow.sh" 0 > "$tmp/out" 2>&1 || rc=$?
if [[ "$rc" == 0 && "$(field result)" == ok ]] && overlay_check "$walo"; then fail "без перевода объект верен — тест не ловит остатки кусков"; fi
echo "   без перевода: rc=$rc ($(field result)), объект неверен"
echo "offsite-chunks-test: ok"
