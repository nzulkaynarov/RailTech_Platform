#!/usr/bin/env bash
# Решение выкладки кандидата в любое время суток (ВЫКЛ-2, DECISIONS 2026-11-27; сокращено DEPLOY-BANNER-SHORT, решение владельца 2026-12-11):
# чистая функция входов, без сети. Тик сервера (auto-deploy.sh) идёт раз в 10 минут.
#   daytime-decision.sh <should> <failed 0|1> <activity N> <banner_start_epoch|-> <now_epoch> [banner_end] [migrations 0|1]
#     should        слово из should-deploy.sh (deploy | skip-same | skip-older | skip-diverged)
#     failed        1 - кандидат в state/failed_tags (откачен автооткатом)
#     activity      число запросов за 30 минут (activity-check.sh)
#     banner_start  starts_at предупреждения на VPS 1 в секундах Unix, «-» - предупреждения нет
#     banner_end    (6-й аргумент, необязательно) конец окна предупреждения: starts_at + minutes; по умолчанию start + 3 минуты
#     migrations    (7-й аргумент, необязательно) 0 - в версии относительно выложенной нет миграций, 1 - есть или определить не удалось
#                   (по умолчанию 1: безопасная сторона)
# Печатает одно слово (код 0):
#   skip                      нечего или нельзя выкладывать (уже выложен, старше, расходится, откачен)
#   deploy-now-no-migrations  миграций нет - выкладываем сразу, без предупреждения и без проверки активности, в любой час
#   deploy-now                миграции есть, но в Платформе никого нет - выкладываем сразу, без предупреждения
#   banner                    миграции есть и кто-то работает - ставим предупреждение на 3 минуты; тик ждёт срок и выкладывает
#   wait                      предупреждение стоит (поставлено прежним тиком, который не дожил до выкладки), его время ещё не пришло
#   deploy-due                время предупреждения пришло (допуск 3 минуты на дрожание крона), окно ещё не закончилось - выкладываем независимо от активности
#   Окно предупреждения закончилось (now > banner_end): люди его уже не видят, предупреждения «нет» - активность проверяется заново
#   (deploy-now или новый banner).
# Код 2 - ошибка вызова.
set -euo pipefail

[ "$#" -ge 5 ] && [ "$#" -le 7 ] || { echo "usage: daytime-decision.sh <should> <failed 0|1> <activity N> <banner_start|-> <now> [banner_end] [migrations 0|1]" >&2; exit 2; }
should="$1"; failed="$2"; activity="$3"; banner="$4"; now="$5"; banner_end="${6:--}"; migrations="${7:-1}"
[[ "$failed" =~ ^[01]$ && "$activity" =~ ^[0-9]+$ && "$migrations" =~ ^[01]$ && "$now" =~ ^[0-9]+$ && ( "$banner" = "-" || "$banner" =~ ^[0-9]+$ ) && ( "$banner_end" = "-" || "$banner_end" =~ ^[0-9]+$ ) ]] \
  || { echo "daytime-decision: неверные аргументы" >&2; exit 2; }

grace=180
if [ "$banner" != "-" ]; then
  [ "$banner_end" != "-" ] || banner_end=$((banner + 180))
  # окно предупреждения прошло - баннера для людей уже нет
  if [ "$now" -gt "$banner_end" ]; then banner="-"; fi
fi
if [ "$should" != deploy ] || [ "$failed" = 1 ]; then echo skip
elif [ "$migrations" = 0 ]; then echo deploy-now-no-migrations
elif [ "$banner" != "-" ]; then
  if [ "$now" -ge $((banner - grace)) ]; then echo deploy-due; else echo wait; fi
elif [ "$activity" -eq 0 ]; then echo deploy-now
else echo banner
fi
