# Runbook: прод на двух VPS — установка, деплой, откат, бэкапы (M5-INF-01)
Статус: действует · Владелец: лид · Обновлено: 2026-10-28

Раскладка и лимиты памяти — `docs/runbooks/servers.md`. Файлы: `infra/compose/prod.yml` (VPS 1, поверх `base.yml`),
`infra/compose/db.yml` (VPS 2), `infra/caddy/Caddyfile.prod`, `infra/deploy/*`, `infra/db/*`, `infra/.env.prod.example`,
`.github/workflows/deploy.yml`. Статус: **установлено на VPS 2026-10-21** (архитектор, резерв Opus): первый успешный деплой
`main @ 735256f7` (run 39565753265) — три домена по HTTPS (Let's Encrypt), `/health` 200, `/ready` CRM — база, S3, LiteLLM `ok`,
`/mcp` снаружи 404. Ошибки первого запуска — §6.

## Как устроено

- **Образы** собирает `deploy.yml` (ночью по расписанию или вручную, п. 2) параллельно, по job'у на образ, и кладёт в GHCR с тегом = полный git sha:
  `rt-crm-backend`, `rt-erp-backend`, `rt-cabinet`, `rt-platform-bff`, `rt-platform-web`, `rt-eds` (сервис документооборота, волна 12), `rt-litellm` (свой образ LiteLLM на Debian, `infra/ai/litellm/`; официальный на прод-CPU не стартует). Деплоится только код, уже входящий в `main`.
- **Релиз** на VPS 1 — каталог `/opt/rt/releases/<sha>/` (`infra/`, `apps/crm/infra/casbin`, `packages/contracts/mcp-tools.json`), `/opt/rt/current` — ссылка на текущий.
  Состояние — `/opt/rt/state/{current_tag,previous_tag}`; хранятся пять последних релизов.
- **Секреты приложений** лежат только на серверах: `/opt/rt/.env.prod` (VPS 1) и `/opt/rt-db/.env.db` (VPS 2), оба `chmod 600`.
  В GitHub environment `production` — лишь доступ к серверу (SSH-ключ, known_hosts) и несекретные имена. Решение принято
  здесь, чтобы десятки секретов приложений не жили в GitHub; владелец вправе передумать (тогда `deploy.yml` дописывается).
- **Redis — два экземпляра с разными паролями** (S0-2, ADR-0013 п. 5): `redis-broker` (брокер и результаты Celery, Channels; AOF, `noeviction`, том `redis_broker_data`) и
  `redis-cache` (кэш и троттлинг ERP, одноразовые `jti`, сессии Платформы, Langfuse; `volatile-lru`). Подробно, с отказами — раздел «Redis: брокер и кэш раздельно» ниже.
- **База** — на VPS 2: PostgreSQL 17 + pgvector, 5 баз, по роли на базу (`crm_app`, `erp_app`, `eds_app`, `litellm_app`, `langfuse_app`),
  `pg_hba` — только TLS и только внутренний IP VPS 1.
- **Порядок деплоя** (`infra/deploy/deploy.sh <sha>`): проверка env → `pull` → **проверка базы CPU образов** (`cpu-baseline-check.sh`: в каждом образе запускается import numpy / litellm.proxy / версия бинаря; образ, которому нужен x86-64-v2, останавливает деплой до дампа и миграций, см. servers.md «CPU прод-VPS»); ту же таблицу команд раньше, в PR, прогоняет CI под эмуляцией CPU `qemu64` (задание `cpu-image`, `make deploy-check`, `scripts/qemu_cpu_check.sh`; servers.md, «Проверка под эмуляцией qemu64») → **pg_dump-гейт** `crm`, `erp` и `eds`
  (`predeploy-dump.sh`; нет читаемого дампа — миграций нет) → миграции CRM, ERP и EDS явно (`AUTO_MIGRATE=false` у ERP, `eds-migrate` = `alembic upgrade head`) → **`publish_letterhead`** (ERP, MAIL-SIG-1: бланк своей компании на шину при каждой выкладке — проекция бланка в CRM иначе пуста до первой правки карточки, и письма уходят без названия, сайта, реквизитов и колонтитула; идемпотентно, сбой деплой не рвёт, только строка `ВНИМАНИЕ` в журнале; руками — `manage.py publish_letterhead` в `erp-backend`) → автоматические секреты (`make-env-prod.sh ensure-secrets` до проверки env: сейчас `REDIS_PROBE_PASSWORD` — пароль пользователя Redis `crm-probe` для «Состояния системы» (права `PING`/`INFO`, ключей не видит), создаётся случайным и не меняется; руками не вписывается; так же `S3_OFFSITE_*` и `EDS_LITELLM_API_KEY` — виртуальный ключ EDS в LiteLLM с префиксом `sk-`, который потом регистрирует одноразовый `eds-ai-gateway` с дневным бюджетом `EDS_AI_DAILY_BUDGET_USD`, EDS-REG) → **`s3-init`** (ключи RustFS, которых нет в списке `S3_*_ACCESS_KEY` файла env, удаляются на каждом деплое — `prune_users` в `init.sh`, ручной ключ деплой не переживёт; `run --rm`: бакеты, ключи и политики доступа RustFS приводятся к `infra/s3/init.sh` на каждом деплое, а не только при первой инициализации; W15-H8b) → `up -d` → smoke → здоровье `eds-api` (у EDS нет домена, smoke его не видит).
- Правило FIX-03: `/mcp` снаружи — 404 на всех доменах, включая Платформу (Caddy); smoke это проверяет.

## 1. Первая установка

Предварительно у владельца: внутренние IP обоих VPS, DNS A-записи `crm.`, `erp.`, `cabinet.railtech.uz` → публичный IP VPS 1,
SSH-доступ (`root` на время установки), ключ деплоя.

### 1.1. Оба сервера: Docker, пользователь, файрвол

```bash
# от root
apt-get update && apt-get install -y ca-certificates curl ufw openssl
curl -fsSL https://get.docker.com | sh          # Docker Engine + compose plugin
adduser --disabled-password --gecos "" deploy && usermod -aG docker deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
# публичный ключ деплоя (парный приватный — секрет DEPLOY_SSH_KEY в GitHub):
echo "<публичный ключ>" >> /home/deploy/.ssh/authorized_keys && chown deploy:deploy /home/deploy/.ssh/authorized_keys
sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/; s/^#\?PermitRootLogin.*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
systemctl reload ssh
# рабочие каталоги, владелец deploy (скрипты и deploy.yml пишут в них без sudo):
install -d -o deploy -g deploy /opt/rt /opt/rt/releases /opt/rt/state          # VPS 1
install -d -o deploy -g deploy /opt/rt-db /var/backups/rt                      # VPS 2
```
Команды для VPS 1 и VPS 2 выполняйте на своём сервере (две последние строки — каждая на своём). У `deploy` нет `sudo`:
всё, что требует root (`db-up.sh`), выполняется отдельным заходом `ssh root@<VPS 2>`.

Файрвол (`ufw`), подставьте внутренние IP:

```bash
# VPS 1 (app): наружу только 80/443 и SSH; S3 RustFS (9000) — только с VPS 2 для выгрузки бэкапов
ufw default deny incoming && ufw default allow outgoing
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw allow 443/udp
ufw allow from <внутренний IP VPS 2> to any port 9000 proto tcp
ufw enable

# VPS 2 (db): наружу только SSH; 5432 — только с внутреннего IP VPS 1
ufw default deny incoming && ufw default allow outgoing
ufw allow 22/tcp
ufw allow from <внутренний IP VPS 1> to any port 5432 proto tcp
ufw enable
```

Docker публикует порты в обход `ufw`: compose поэтому связывает `5432` (db.yml) и `9000` (prod.yml) с внутренними IP,
а не с `0.0.0.0` — после установки проверьте снаружи (`nmap -p 5432,9000 <публичный IP>` — закрыто).

### 1.2. Файл переменных

На VPS 1, от `deploy`, из клона/копии репозитория (достаточно каталога `infra/`):

```bash
infra/deploy/make-env-prod.sh init            # создаёт /opt/rt/.env.prod, секреты — случайные
nano /opt/rt/.env.prod                         # впишите вручную: APP_INTERNAL_IP, DB_INTERNAL_IP, ACME_EMAIL,
                                               # домены, TELEGRAM_*, ANTHROPIC_API_KEY/GEMINI_API_KEY, SMTP_*, BACKUP_EXT_*
(umask 077; infra/deploy/make-env-prod.sh extract-db > /tmp/env.db)    # часть для VPS 2 (файл с секретами — только для владельца)
scp /tmp/env.db deploy@<VPS 2>:/opt/rt-db/.env.db && shred -u /tmp/env.db
infra/deploy/make-env-prod.sh drop-db-only    # убрать с VPS 1 то, что нужно только VPS 2 (суперпользователь, ключи бэкапа)
```

`SUPPORT_EMAIL` — запасной адрес поддержки в письмах клиентам (СЦ-3); основной задаётся в Платформе: Настройки · Компания ·
Налоги и валюты. Пустой или заглушка `…@example.com`/`.org` — предупреждение в журнале `deploy.sh`, выкладка идёт дальше.

`init` даёт обоим Redis разные случайные пароли (`REDIS_BROKER_PASSWORD`, `REDIS_CACHE_PASSWORD`). В `.env.prod`, созданном до S0-2, старая `REDIS_PASSWORD` больше
не читается: повторный `init` допишет две новые переменные (потом `drop-db-only`, как ниже), строку `REDIS_PASSWORD` можно удалить.

Сохраните офлайн копию обоих файлов и отдельно `BACKUP_ENC_PASSPHRASE`, `WAL_ENC_KEY` и `LITELLM_SALT_KEY` (потеря первой — потеря внешних копий
бэкапа; второй — потеря WAL-архива: восстановления на момент времени не будет; третьей — расшифровки ключей провайдеров в БД LiteLLM). После `drop-db-only` повторный `init` вернёт удалённые
переменные — на VPS 1 его запускать только для добавления новых и снова выполнять `drop-db-only`.

### 1.3. VPS 2: база

```bash
# каталог infra скопирован от deploy в /opt/rt-db/infra, /opt/rt-db/.env.db на месте (п. 1.2)
ssh root@<VPS 2> /opt/rt-db/infra/deploy/db-up.sh      # только от root: chown сертификата на uid 999
```

Скрипт создаёт сертификат TLS (самоподписанный, `sslmode=require`; проверка `verify-ca` — после пилота), `pg_hba.conf` с IP VPS 1,
собирает образ `postgres` со встроенным WAL-G (и проверяет, что `wal-g` стартует на CPU сервера), поднимает `postgres`, `walg` и `backup`, создаёт роли и базы (`crm`, `erp`, `litellm`, `langfuse`, `pgvector` в `crm`). Повторный запуск
безопасен и применяет смену паролей из `.env.db`. Проверка с VPS 1:
`docker run --rm -e PGPASSWORD=… -e PGSSLMODE=require pgvector/pgvector:0.8.7-pg17 psql -h <DB_INTERNAL_IP> -U crm_app -d crm -c 'select 1'`.

### 1.4. GitHub environment `production`

Settings → Environments → `production` (с ВЫКЛ-1, 2026-11-27: **без** Required reviewers, Deployment branches = только `main` — ночная выкладка по расписанию не ждёт человека; одобрение ручного deploy/rollback — в отдельном environment `production-approval`, см. ниже):

| Тип | Имя | Значение |
|---|---|---|
| Secret | `DEPLOY_SSH_KEY` | приватный ключ деплоя (пользователь `deploy` на VPS 1) |
| Secret | `DEPLOY_KNOWN_HOSTS` | вывод `ssh-keyscan -t ed25519 <публичный IP VPS 1>`, отпечаток сверен с консолью хостера |
| Variable | `DEPLOY_HOST` | публичный IP или имя VPS 1 |
| Variable | `DEPLOY_USER` | `deploy` |
| Variable | `CRM_DOMAIN`, `ERP_DOMAIN`, `CABINET_DOMAIN` | три домена |
| Variable | `PLATFORM_DOMAIN` | домен Платформы для smoke с раннера; необязательна — по умолчанию `platform.railtech.uz`. Сам домен для Caddy и `deploy.sh` берётся из `/opt/rt/.env.prod` на сервере |

**GitHub environment `production-approval`** (ВЫКЛ-1): без секретов и variables, **Required reviewers = владелец**. Его использует только
job `approve` — он запускается при ручном `deploy`/`rollback` и держит выкладку до решения владельца; ночной запуск по расписанию его
пропускает. Так секреты не дублируются: они остаются только в `production`.

## 2. Первый деплой и обычный деплой

### Как запускается деплой (W14-S4)

**Автоматическая выкладка — таймер сервера (ВЫКЛ-3, DECISIONS 2026-11-28).** Расписание GitHub на этом репозитории опаздывало на 6–9 часов
(крон «01:00» срабатывал между 07:00 и 11:00 по Ташкенту, дневные тики не срабатывали вовсе), поэтому кроны из `deploy.yml` убраны, а
выкладку ведут часы самого сервера. Три части:

1. **Образы** — workflow `images.yml` (`workflow_run` после «CI» на push в `main` с итогом success): собирает семь образов и кладёт в GHCR с тегом
   = полный sha. Секретов production нет. `rt-cabinet` зашивает адрес CRM (`VITE_CRM_URL`) из **переменной репозитория `CRM_DOMAIN`**
   (Settings → Secrets and variables → Actions → Variables; домен CRM без схемы, не секрет), потому что переменные environment `production`
   из job без environment недоступны; нет переменной — сборка `rt-cabinet` падает, набор образов неполный, сервер ничего не выкладывает.
   Образы sha «готовы», когда в GHCR есть манифест каждого из семи (маркера отдельно нет: сервер проверяет манифесты).
2. **Таймер** — `infra/deploy/systemd/rt-auto-deploy.timer` на VPS 1, раз в 10 минут (через 10 минут после окончания предыдущего тика), запускает
   `infra/deploy/auto-deploy.sh` от пользователя `deploy` из `/opt/rt/current`.
3. **Ручной путь** — Actions → Deploy → `deploy` | `rollback` | `build` с одобрением владельца (ниже). Ручные `deploy.sh` и `rollback.sh` идут под тем же
   замком `/opt/rt/state/deploy.lock` (`flock`), что и таймер, поэтому одновременно с автовыкладкой не работают (ручной ждёт замок до 30 минут,
   тик таймера при занятом замке просто пропускается).

**Что делает один тик `auto-deploy.sh`** (по порядку; на каждом шаге «нечего делать» — запись в журнал и выход):

1. Замок `state/deploy.lock` (`flock -n`); занят — `locked`. Есть файл `state/auto-deploy.paused` — `paused`.
2. Кандидат — новейший **собственный** коммит `main` (first-parent) с зелёной «CI ok» (тот же критерий, что у `pick-green-main.sh`) **и статусом коммита `stand-ok` = success**. **Отметка считается только от своего издателя:** «CI ok» — только check-run приложения CI хостинга (`app.slug`, переменная `AD_CI_APP_SLUG`, по умолчанию `github-actions`), `stand-ok` — только статус, поставленный логином из `AD_STAND_OK_LOGINS` (через пробел, по умолчанию владелец репозитория). Отметки остальных не рассматриваются: они и не ставят, и не снимают. `scripts/stand-ok.sh` запускают под таким логином (`gh auth status`)
   (решение владельца 2026-11-28: на прод ничего не идёт, пока не проверено на тестовом стенде). Статус ставит архитектор после приёмки **ровно этого
   sha** на стенде: `scripts/stand-ok.sh <sha>` (`gh api` → `POST /repos/…/statuses/<sha>`, контекст `stand-ok`); снять — `scripts/stand-ok.sh --revoke <sha>`
   (позднее состояние failure отменяет раннее success). Нет статуса — тик пишет в журнал `wait-stand` с результатом «ждёт проверки на стенде» (то же в
   `auto-deploy.status.json`) и ничего не делает; новейший sha без `stand-ok` пропускается, берётся новейший с обоими условиями.
   **First-parent:** это слияния PR и прямые коммиты `main`; коммиты влитой ветки (в том числе голова PR со своей зелёной «CI ok») не кандидаты, не называются
   в `wait-stand` и не тратят лимит проверок. `stand-ok` ставится на коммит `main`: на коммите ветки тик его не увидит. У API списка коммитов такого режима нет —
   тик идёт по `parents[0]` от головы `main`, при нужде читая следующую страницу списка (по 100 коммитов, не больше 3 страниц и 30 своих коммитов `main`;
   дальше не ищет и ничего не выкладывает). Способ чтения: GitHub API **с обязательным** `GITHUB_TOKEN` (только чтение, п. «Токен» ниже); без него тик пишет `no-token` и ничего не делает. Анонимный лимит 60 запросов/час
   не годится: ответ 304 не списывается с лимита только у запросов с заголовком `Authorization`, а день с 10+ слияниями после последнего `stand-ok` даёт 11+ запросов за тик. Список коммитов
   и проверки читаются с ETag; зелёная «CI ok» кэшируется навсегда (за тик не больше 8 новых проверок «CI ok», не больше 30 своих коммитов `main` и 3 страниц списка; остановился на пределе, не найдя кандидата, — `result` называет предел), **`stand-ok` не кэшируется** — читается на каждом тике, ещё раз после проверки
   образов (до баннера) и ещё раз после скачивания релиза, прямо перед выкладкой: снятие (`--revoke`) действует и в окне баннера, ожидания образов и `activity-unknown`
   (журнал `stand-revoked`, баннер, поставленный самим скриптом, снимается). Обычный тик — 1 запрос списка. Худший тик: 3 commits + 8 check-runs + до 30 statuses + 2 перечитывания + 1 compare + 2 (коммит и дерево для скачивания релиза) + 1 tarball (откат после них) = 47 запросов,
   6 тиков в час = 282 из 5000.
   Сбой API или лимит — отступление 10, 20, 40, 60 минут (`state/auto-deploy.backoff`), журнал `api-unavailable`, затем `api-backoff`; **ничего не выкладывается**.
3. Пропуск: кандидат равен `current_tag` (`up-to-date`; заодно снимается баннер, давно отыгравший свою минуту), лежит в `state/failed_tags` (`skip-failed`),
   старше выложенного (`skip-older`) или расходится с ним (`skip-diverged`, сравнение — API `compare`).
4. Образы: в GHCR должны быть манифесты всех образов кандидата (анонимный запрос; нет — `wait-images`, ждём следующего тика).
5. Решение (`daytime-decision.sh`, **в любое время суток**; решение владельца 2026-12-11, DEPLOY-BANNER-SHORT; ночного окна как отдельного режима нет).
   Сначала тик определяет, есть ли в версии миграции: разница выложенной версии (`current_tag`) и кандидата из API `compare` (тот же запрос, что и проверка
   «старше/расходится»; один запрос `per_page=1`: список `files` GitHub отдаёт только на первой странице и не больше 300 файлов на всю разницу, страницы листают коммиты).
   Путь с `migrations/` или `alembic/versions/` (CRM и EDS — Alembic, ERP и rt-bus — Django; учитывается и прежнее имя переименованного файла) — миграции есть.
   Миграции, приходящие с зависимостями, по путям не видны, поэтому изменение `apps/erp/backend/requirements*.txt` (подъём Django и contrib) или файлов `infra/compose/**` (версии образов
   со своими базами) тоже считается «миграции возможны». **Список файлов не пришёл, файлов 300 и больше (ответ мог быть обрезан) или первая выкладка без `current_tag` — считаем, что миграции есть.**
   Дальше:

   | Условие | Решение тика (`decision` в журнале) |
   |---|---|
   | Стоит чужой баннер (поставлен не тиком, например срочный ручной из этого runbook; у тика есть своя отметка `state/auto-deploy.banner`), его окно не прошло | прежнее поведение, независимо от миграций: тик его не стирает; срок далеко — `wait-banner`, срок пришёл (допуск 3 минуты) — `deploy-due`; выкладка после успеха снимает файл, как и раньше |
   | Миграций нет | `deploy-now-no-migrations`: выкладка сразу, без баннера и без проверки активности, в любой час |
   | Миграции есть, за 30 минут в Платформе никого нет (`activity-check.sh`: успешные запросы к BFF, кроме `/api/v1/health` и `/bus/`) | `deploy-now`: сразу, без баннера |
   | Миграции есть, кто-то работает | `banner-3m`: баннер «Обновление Платформы в ЧЧ:ММ — работа прервётся на 2–3 минуты» (planned, `minutes` = 3), время — целая минута через 3–4 минуты от момента постановки. Релиз скачивается до баннера, и срок считается **после** скачивания (иначе при долгом скачивании время прошло бы, и файл предупреждения ушёл бы на завтра); затем **тик сам ждёт срок в том же запуске под тем же замком** (`sleep`, не отдельный тик: тик идёт раз в 10 минут, а баннер не должен висеть дольше срока и пропадать до выкладки) и выкладывает. Перед ожиданием и после него `stand-ok` читается заново, пауза (`auto-deploy.paused`) во время ожидания снимает свой баннер без выкладки; тик, убитый (TERM/INT) на ожидании, снимает свой баннер и не выкладывает (`result` = `interrupted`) |
   | Миграции есть, активность прочитать не удалось | `activity-unknown`, ничего не делаем |
   | Баннер остался от прежнего тика, не доживавшего до выкладки (его убили на ожидании), и срок пришёл (допуск 3 минуты) | `deploy-due`: выкладка независимо от активности; срок ещё далеко — `wait-banner`; окно баннера (3 минуты) прошло — баннера «нет», решение заново |

   Ручной запуск тика (`auto-deploy.sh`) держит замок на время ожидания (до 4 минут): ручной deploy в это время ждёт замок, как и при обычной выкладке.
6. Выкладка: скачиваются **только нужные пути** (`infra/`, `apps/crm/infra/casbin`, `packages/contracts/mcp-tools.json`, `scripts/maintenance-notice.sh`; около 90 файлов,
   ~1 МБ вместо архива репозитория ~657 МБ; нужны только `curl` и `python3`, git на сервере не нужен): `git/commits/<sha>` (sha в ответе совпадает, берётся tree) → `git/trees/<tree>?recursive=1` →
   файлы с `raw.githubusercontent.com` по sha, у каждого сверяется git-хеш blob'а (sha берётся из списка коммитов `main`, так что это коммит `main`; токен - только через файл заголовка).
   Любой сбой этого пути (коммит не тот, хеш не сошёлся, дерево обрезано, сеть) - одна попытка прежним тарболом (имя каталога содержит sha), в stderr `основной путь не удался`,
   в журнале `"fetch":"tarball"`. Файлы → в
   `/opt/rt/releases/<sha>` → `deploy.sh <sha>`
   (pg_dump-гейт, миграции, up, smoke на сервере по 127.0.0.1, проверка EDS), проверка EDS).
   **Права релиза (DEPLOY-FETCH-PERMS):** перед `mv` каталоги релиза приводятся к 755, файлы к 644/755 (исполняемые — 755) независимо от umask пользователя `deploy` (на сервере 027): контейнер CRM монтирует `apps/crm/infra/casbin` под другим uid, и каталог 750 давал `PermissionError` на `model.conf` на каждом запросе с RBAC (BFF 503 на «Сотрудники», «Роли и права»), при этом `/health` оставался 200. Поэтому `deploy.sh` после smoke проверяет из контейнера (`crm_rbac_readable`: `model.conf` и `policy.seed.csv` в `/app/casbin` читаются); сбой — `die`, то есть автооткат. Тесты: `auto-deploy-test.sh` (umask 027, оба пути), `crm-rbac-readable-test.sh`. Сами `deploy.sh` и `rollback.sh` до `up` тоже открывают каталоги своего релиза на чтение (`release_readable` в `lib.sh`, тест `release-readable-test.sh`): релиз мог скачать тик прежней версии, ещё без нормализации прав, — без этого первая выкладка с новой проверкой откатилась бы сама.
7. Исход: `ok`; сбой **после** переключения `current_tag` — `rollback.sh` и sha в `failed_tags` (`rolled-back`; `rollback-failed` — прод требует рук, п. 3);
   сбой **до** переключения (pull, дамп, миграции) — `failed-before-switch`, на третьем подряд — `gave-up` и sha в `failed_tags`. Баннер снимается при любом исходе
   выкладки. Откат, `failed_tags`, `stand-ok` и журнал решений (`AD_DECISION`/`AD_RESULT` — поля `decision`/`result`) — прежние. Миграции не откатываются (п. 3).

**Журнал и состояние** (на VPS 1, `/opt/rt/state/`):
- `auto-deploy.log` — одна JSON-строка на тик: `{"ts","sha","decision","result","duration_s","fetch","door_closed_s"}` (`door_closed_s` — сколько секунд 80/443 не отвечали, `null` — не замерялось; `fetch`: `slim` - скачаны только нужные пути, `tarball` - откат на архив всего репозитория, `-` - релиз не качали; в `result` после `; обход остановлен на пределе: …` — какой предел обхода `main` сработал); ротация по 512 КБ, три копии `.1`–`.3`. Смотреть: `tail -n 20 /opt/rt/state/auto-deploy.log`,
  вывод `deploy.sh` последней выкладки — `auto-deploy.deploy.log`, служебный журнал юнита — `journalctl -u rt-auto-deploy -n 50`.
- `auto-deploy.status.json` — последнее состояние (`ts`, `paused`, `current_tag`, `previous_tag`, `last_sha`, `last_decision`, `last_result`, `last_deploy_ts`); его покажет «Состояние» Платформы.

**Ручной Deploy и стенд.** Шаг «Проверка на стенде» в `prepare` ручного deploy смотрит статус `stand-ok` на sha и, если его нет, громко предупреждает
(`::warning::` и блок «ВНИМАНИЕ: не проверено на стенде» в сводке запуска), но **не блокирует**: гейтом остаётся одобрение владельца (`approve`).

**Пауза.** `touch /opt/rt/state/auto-deploy.paused` — тики идут, но ничего не выкладывают (в журнале `paused`); вернуть — `rm /opt/rt/state/auto-deploy.paused`.
Полная остановка — `sudo systemctl disable --now rt-auto-deploy.timer`.

**Токен.** `GITHUB_TOKEN` нужен всегда (даже при публичном репозитории); при приватном репозитории анонимные GHCR тоже перестанут работать. На VPS 1 создаётся `/opt/rt/auto-deploy.env` (chmod 600, владелец `deploy`) со строками
`GITHUB_TOKEN=<fine-grained, только этот репозиторий: Contents — Read, Commit statuses — Read; отдельного права Checks у fine-grained токена нет — проверки публичного репозитория читаются с Contents>`, `GHCR_USER=<логин>`, `GHCR_TOKEN=<токен с read:packages>`; скрипт подхватывает файл сам
(юнит читает его как `EnvironmentFile`), перед выкладкой делает `docker login ghcr.io`, после — `logout`. Лимит API с токеном — 5000 запросов/час. `GHCR_USER` и `GHCR_TOKEN` нужны только для приватных пакетов.

**Автовыкладка: установка** (один раз, от root на VPS 1; делает архитектор после слияния; в репозитории и на проде ничего не ставится само):
```bash
# 1. дождаться, чтобы в /opt/rt/current лежал релиз с auto-deploy.sh: Actions → Deploy → deploy на sha слияния (одобрение владельца)
ls /opt/rt/current/infra/deploy/auto-deploy.sh /opt/rt/current/scripts/maintenance-notice.sh
# 1а. токен: /opt/rt/auto-deploy.env (chmod 600, владелец deploy) со строкой GITHUB_TOKEN=<fine-grained, только чтение>; без него тики пишут no-token
# 2. юниты
install -m 644 /opt/rt/current/infra/deploy/systemd/rt-auto-deploy.service /opt/rt/current/infra/deploy/systemd/rt-auto-deploy.timer /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now rt-auto-deploy.timer
# 3. проверка: один тик руками и журнал
sudo -u deploy bash /opt/rt/current/infra/deploy/auto-deploy.sh; tail -n 3 /opt/rt/state/auto-deploy.log
systemctl list-timers rt-auto-deploy.timer
```
**Без root — cron пользователя `deploy`** (так установлено на VPS 1 с 2026-12-08: root входит только по ключу, у `deploy` нет sudo). Тот же скрипт, тот же
замок и тот же файл токена; юниты systemd не ставятся. Установка от `deploy`:
```bash
printf '%s\n' '*/10 * * * * [ -f /opt/rt/current/infra/deploy/auto-deploy.sh ] && nice -n 5 /bin/bash /opt/rt/current/infra/deploy/auto-deploy.sh >/dev/null 2>&1' | crontab -
crontab -l; tail -n 3 /opt/rt/state/auto-deploy.log
```
Остановка — `crontab -r` (или пауза файлом `auto-deploy.paused`, как выше). Если позже ставятся юниты systemd, cron снимается: два расписания одному скрипту не нужны (замок не даст выложить дважды, но журнал удвоится).

Нужны `flock`, `curl`, `python3`, `tar` (есть в Ubuntu); `docker` — под пользователем `deploy`. Одновременно в GitHub: переменная репозитория `CRM_DOMAIN`
(см. выше). Обновление самого `auto-deploy.sh` приезжает с обычной выкладкой (юнит запускает файл из `/opt/rt/current`); юниты при правке ставятся заново.
Это безопасно для выкладки, которая принесла новую версию скриптов: тик запущен из каталога своего (старого) релиза `/opt/rt/releases/<sha>`, `deploy.sh` новой версии лежит в новом каталоге, симлинк
`current` переключается в конце `deploy.sh`, а `cleanup_old` оставляет текущий и предыдущий релизы, поэтому файлы работающего тика не меняются и не удаляются под ним;
новая логика начинается со следующего тика.

**Тесты** (входят в `make deploy-check`): `deploy-door-test.sh` (вход при выкладке и журналы уходящей версии), `auto-deploy-test.sh` — таблица со стабами API/GHCR/часов/активности: нет нового, нет `stand-ok` (ждёт стенда) / новейший без него / только first-parent (голова и коммиты влитой ветки, ветка длиннее страницы списка) / снятый `stand-ok` (в парсере, после баннера, после ожидания образов, между выбором и выкладкой), нет токена, без миграций (при любой активности и в любой час) → сразу, миграции и тишина → сразу, миграции и активность → баннер 3 минуты → выкладка по сроку, разницу определить не удалось → как с миграциями, оставшийся баннер, настоящий `banner_set` (3 минуты),
образы неполные, failed-tag, старше/расходится, API недоступен и отступление, smoke упал → откат и failed-tag, три сбоя до переключения, замок занят, пауза, ротация журнала, ETag;
`daytime-decision-test.sh` — чистая функция решения; `deploy-jobgraph-test.py` — какие jobs `deploy.yml` запускаются на каждое событие, нет `schedule`, `images.yml` согласован с `deploy.yml` и сервером, ручная
выкладка идёт под замком.

**Шаги ручной выкладки** (Actions → Deploy):

1. **`prepare`** (без секретов; первым шагом отменяет более старые запуски Deploy в статусах waiting/queued/pending — забытый запуск ничего
   не держит): `sha`; проверка, что он входит в `main`; проверка, что на нём **зелёная «CI ok»**.
2. **`build`**: шесть образов параллельно (по job'у на образ, кэш `type=gha,scope=<образ>`), push в GHCR с тегом = полный git sha.
   Без environment и без секретов — только `GITHUB_TOKEN`. `rt-cabinet` собирает job `deploy`.
3. **`deploy`** (environment `production`, секреты): собирает `rt-cabinet`, загружает релиз на VPS 1, `deploy.sh` (pg_dump-гейт, миграции,
   up), smoke четырёх доменов с раннера, снимает баннер. **Автооткат:** не прошёл smoke `deploy.sh` или раннера (после переключения `current_tag`; сбой до переключения — pull, миграции, pg_dump-гейт — не откатывает) — `rollback.sh` на предыдущий тег + smoke, баннер
   снимается, запуск **красный** (выкладка не считается успешной; миграции не откатываются, п. 3). Откаченный sha записывается на VPS 1 в `/opt/rt/state/failed_tags`: ночная выкладка его больше не берёт (и баннер не ставит), ручной deploy — берёт.

**Вручную — с одобрением.** Actions → Deploy → Run workflow, `action` = `deploy` | `rollback`: job `approve` (environment
`production-approval`) ждёт владельца, потом идут `build`/`deploy` либо `rollback`. Очередь: concurrency `deploy-production` стоит на jobs
`deploy` и `rollback`, поэтому запуск, ждущий одобрения, группу не держит; следующий запуск Deploy отменяет устаревшие ожидающие.

**Дневное срочное исправление** (ошибка или тупик на проде, блокирующий работу сейчас): ручной deploy на sha слитого исправления.
Если в версии нет миграций или 30 минут в Платформе нет активных пользователей — выкладываем сразу; иначе сначала баннер на 3 минуты:
`scripts/maintenance-notice.sh set <ЧЧ:ММ> 3 urgent` (ЧЧ:ММ = сейчас + 3 минуты, ташкентское).

**Версия и «Что нового» (W-REL).** Версия Платформы в «О системе» — «Платформа ГГГГ.ММ.ДД · sha»: дату выкладки `deploy.sh` пишет
в каталог релиза (`/opt/rt/releases/<тег>/.released_at`, один раз; повтор деплоя и откат её не меняют) и передаёт BFF как
`RT_RELEASE_DATE` → `PLATFORM_RELEASE_DATE` (prod.yml), тег — `PLATFORM_RELEASE`; sha и дата сборки зашиты в образ BFF (build-args job
`build`). После успешной выкладки job `release-notes` собирает строки «Для пользователей» из PR, влитых с прошлого `current_tag`
(`scripts/release_notes.py`), и открывает **черновой** PR `docs: «Что нового» <дата>` (ветка `release-notes/<дата>-<sha>`; запись
`docs/kb/help/changelog/<дата>.md` и копия для сборки). Архитектор правит заголовок и формулировки и переводит PR в «Ready for
review» — CI запускается от человека, в `main` запись попадает обычным слиянием и видна сотрудникам со следующей выкладкой (окно
«Платформа обновлена» и отметка «Новое» у «?»). Строк нет — PR нет; job упал — выкладка не отменяется, запись собирается вручную:
`scripts/release_notes.py --from <прошлый sha> --to <sha> --repo <владелец/репо> --out-dir docs/kb/help/changelog`, затем
`make -C apps/platform kb-sync`. Создать PR job может, только если в настройках репозитория разрешено «Allow GitHub Actions to create
and approve pull requests» — включено владельцем 2026-11-14 (DECISIONS, BACKLOG B-WREL-3 закрыт); выключат — черновик снова останется
в ветке, артефакте и сводке прогона.

**Старый и повторный sha.** Автовыкладка (таймер сервера) не берёт sha, равный выложенному, старше него, расходящийся с ним или из `failed_tags`
(инцидент 2026-10-28: два автодеплоя подряд, старый релиз лёг поверх нового); решение — `infra/deploy/should-deploy.sh` по git-истории для ручного
запуска (в журнал пишется, что решила бы автовыкладка) и API `compare` на сервере (`auto-deploy.sh`). **Откат на более старый релиз и повтор выкладки — только
ручным запуском** (`workflow_dispatch`, `action = deploy` с нужным ref, либо `rollback`): ручной `deploy` выкладывает всегда. Одобрение `production`
запрашивается и для запуска, который не нужен: устаревший запуск проще нажать **Reject**. Тест логики: `infra/deploy/tests/should-deploy-test.sh`.

**Повторы при сбое сети к GHCR.** Обращения к `ghcr.io` на VPS 1 (`docker login` из `deploy.yml`, `compose pull` в `deploy.sh`, `rollback.sh`,
`reset-prod.sh`) идут через `retry` из `infra/deploy/lib.sh`: до 5 попыток с паузами 5, 10, 20, 40 с при любом коде выхода ≠ 0 (типичный сбой -
«net/http: TLS handshake timeout»). В журнале - метка и номер попытки, без аргументов команды и токена. После пятой неудачи поведение прежнее:
деплой падает (в `rollback.sh` pull по-прежнему необязателен - используются локальные образы). Тест: `infra/deploy/tests/retry-test.sh`
(входит в `make deploy-check`).

**Вручную.** Actions → **Deploy** → Run workflow:

| `action` | `ref` | Что делает |
|---|---|---|
| `deploy` | `main` или sha, входящий в `main` | `prepare` (включая «CI ok» на sha), `build`, `deploy` после одобрения владельца (`approve`), под замком сервера |
| `rollback` | не используется | откат на предыдущий тег (п. 3) |
| `build` | любой ref (ветка задачи) | только сборка всех девяти образов параллельно: **без push в GHCR**, без `production`, SSH и секретов; CI не проверяется. Нужен, чтобы замерить время сборки и убедиться, что образы собираются; прод не затрагивается |

Режим `build` не кладёт образы в реестр сознательно: тег — это sha коммита ветки, которого нет в `main`, а деплоится только слитый код;
кэш сборки при этом пишется (в область кэша ветки — на `main` он не влияет, ветка читает кэш `main`).

Порядок и сбои деплоя:

1. Сборка и push образов в GHCR (восемь в `build`, `rt-cabinet` в `deploy`); загрузка релиза на VPS 1.
2. `deploy.sh` на сервере. Если упал **pg_dump-гейт** — миграции не запускались, сервисы не тронуты; чините доступ к базе и запускайте снова.
3. Smoke с сервера и с раннера: `/health` CRM, ERP, Cabinet — 200, `/api/v1/health` Платформы — 200 и `status: ok`, `erp…/mcp/erp/`, `erp…/api/integration/v1/health`, `erp…/admin/` и `<платформа>/mcp/x` — 404.

На первом запуске Caddy получает сертификаты Let's Encrypt — DNS должен уже указывать на VPS 1, порты 80/443 открыты. После деплоя:

- свою компанию ERP создаёт мастер первого запуска (п. «Первый вход», FIX-65); `OWN_COMPANY_ID` вписывать не нужно — только если
  в базе окажется несколько компаний-продавцов с участниками;
- Telegram принимает отдельный сервис `crm-bot` (S0-4; `python -m app bot`, тот же образ `rt-crm-backend`, одна реплика, порт 8001 только
  внутри сети): Caddy отдаёт `/telegram/webhook` ему, а не `crm-api`; секретный заголовок проверяет он же. `crm-api` бота не запускает —
  его перезапуск бота не останавливает, и наоборот. Смена токена в «Подключениях» доходит до `crm-bot` через БД (до пары секунд), руками
  его перезапускать не нужно; режим (`TELEGRAM_MODE`) — только `.env.prod` и `up -d crm-bot`. При выкладке старый `crm-api` с ботом и новый `crm-bot` могут недолго работать вместе — кратковременный `409` от Telegram ожидаем. Подробности — `docs/runbooks/crm-bot.md`;
- Telegram-вебхук ставит `crm-bot` сам при `TELEGRAM_MODE=webhook`; адрес берётся из `CRM_DOMAIN` (`https://<CRM_DOMAIN>/telegram/webhook`,
  `prod.yml`), вписывать `TELEGRAM_WEBHOOK_URL` вручную не нужно — задавайте её, только если вебхук должен идти на другой https-адрес
  (явное значение переопределяет). Режим `webhook` с пустым или не-https адресом бота не запускает и вебхук не трогает: в журнале CRM
  `bot_webhook_not_configured`, в «Центре внешних сервисов» → Telegram — сбой «Вебхук Telegram не настроен» с подсказкой; там же
  фактический адрес вебхука и последняя ошибка доставки из `getWebhookInfo`. Если на VPS адрес был вписан вручную — после выкладки
  с этим изменением строку можно убрать из `.env.prod` (значение по умолчанию совпадёт);
- Ссылки в письмах сотрудникам (приглашение, сброс пароля; W15-H8a): «Вход: `<адрес Платформы>/login`». Адрес CRM берёт из `PLATFORM_PUBLIC_URL`
  (в `prod.yml` по умолчанию `https://${PLATFORM_DOMAIN}`, в dev — `http://platform.localhost:${HTTP_PORT}`), так что на проде отдельно ничего
  вписывать не нужно — `PLATFORM_DOMAIN` уже обязателен. `PLATFORM_PUBLIC_URL` в `.env.prod` — только переопределение (другая схема или
  порт). Там же `CRM_PUBLIC_URL` (`https://${CRM_DOMAIN}`) — значение по умолчанию «Настройки» → «Компания» → адрес CRM вместо `http://localhost`;
  адрес, заданный админом, не перетирается. Нет адреса Платформы — приглашение и сброс по почте отвечают 409, пароль не меняется. Адрес с `localhost`
  на проде (или не заданный) виден предупреждением в «Состоянии системы» → «Адреса для ссылок»;
- Langfuse (`RT_PROFILES=…,observability`, включён с 2026-11-12) открывается SSH-туннелем: `ssh -L 3000:127.0.0.1:3000 deploy@<VPS 1>`,
  затем `http://localhost:3000`. Проект «Platform», его ключи (`CRM_LANGFUSE_*`) и администратор создаются сами при старте
  `langfuse-web` (headless init, `prod.yml`); ключи и пароль администратора генерирует деплой (`ensure-secrets`). Вход: адрес
  `LANGFUSE_ADMIN_EMAIL` (по умолчанию `admin@<PLATFORM_DOMAIN>`) и пароль `LANGFUSE_ADMIN_PASSWORD` из `/opt/rt/.env.prod`; регистрация закрыта.
  Трейсы пишут CRM (SDK) и, колбэком на своих ключах в LiteLLM, ERP и EDS (`erp-ai-gateway`, `eds-ai-gateway` на каждом деплое);
  docling (`RT_PROFILES=…,kb-ingest`, включён с 2026-11-12) читает текст документов клиентов, `DOCLING_URL=http://docling:5001` в `prod.yml`.
  База знаний по-прежнему принимает только Markdown по `docs/kb/FORMAT.md` (готовит человек или ИИ-агент по `docs/kb/PROMPT.md`).

**Бот в сервисном режиме требует `erp-mcp` (M3-CRM-07).** `erp-mcp` (инструменты ERP для агента CRM) лежит под профилем `mcp`; бот
берёт из него данные клиента («где мой счёт», «когда поставка», цена клиенту) и без него на такие вопросы честно отвечает «не могу
проверить» и заводит запрос менеджеру. Поэтому на проде профиль включён: в `infra/.env.prod.example` стоит `RT_PROFILES=mcp`, а в
уже созданном `/opt/rt/.env.prod` его добавляют вручную (`RT_PROFILES=mcp`, через запятую с остальными, например
`mcp,observability`; вместе с `observability` и `kb-ingest` 8 ГБ хватает не на все три — `erp-mcp` занимает ≈ 200 МБ). Затем обычный
деплой; снаружи `/mcp` остаётся 404 (smoke). Ключ `ERP_MCP_CONTEXT_KEY` один на CRM и ERP: им CRM подписывает контекст каждого
вызова, `erp-mcp` его проверяет (значение уже в `.env.prod`). Файл контракта едет в релизе: `/opt/rt/releases/<sha>/packages/contracts/
mcp-tools.json` монтируется в контейнер по пути `../../packages/contracts/mcp-tools.json` от `prod.yml` (без файла сервис не стартует).
Проверить после деплоя: `docker compose ps erp-mcp` — `healthy`; в логе CRM нет `erp_mcp_call_failed` с `kind=context_rejected` (это
расхождение ключей между CRM и ERP) и нет `kind=unavailable` (сервис не запущен — профиля нет в `RT_PROFILES`). Выключить ходы бота к ERP,
не останавливая `erp-mcp`: `ERP_MCP_ENABLED=false` в `.env.prod`.

**Схемы событий и подписки шины (B3, L14; раньше M5-INF-01c).** Каталог контрактов `packages/contracts/events` и
`packages/contracts/bus` вшит в образ ERP (`/opt/rt/contracts`, `RT_BUS_CONTRACTS_DIR`, `RT_BUS_SUBSCRIPTIONS`): образ собирают
`deploy.yml` и compose с именованными контекстами `rtbus` и `contracts`, монтирований схемы из релиза и проверки файла в
`deploy.sh` больше нет (`events.schema.json` снят). Тело каждого события шина проверяет строго до записи в outbox — несоответствие
это ошибка операции, а не строка в логе. Проверить после деплоя: `docker compose exec erp-backend ls /opt/rt/contracts/events/erp`
(22 схемы), `docker compose exec erp-backend python manage.py bus_retry --metrics`; порядок эксплуатации — `rt-bus-erp.md`.

Вручную с сервера (без Actions): `/opt/rt/releases/<sha>/infra/deploy/deploy.sh <sha>`; без миграций и дампа — `make up-prod RT_IMAGE_TAG=<sha>`.

**Долгие служебные сервисы при выкладке не перезапускаются, если не изменились (BEK-1).** Compose пересоздаёт контейнер, когда
меняется его описание, а путь `../offsite/offsite-sync.sh` внутри каталога релиза менялся на каждой выкладке — и внешняя копия
бэкапов (`offsite-backup`, выгрузка идёт часами при `OFFSITE_BWLIMIT=2M`) обрывалась после каждого деплоя, ни одна копия не
успевала закончиться. Теперь `compose()` в `lib.sh` кладёт скрипт в `/opt/rt/ops/offsite-sync.<sha256:12>.sh` (`stable_ops_file`; только
если такого содержимого ещё нет, хранятся пять последних) и передаёт путь в `OFFSITE_SCRIPT_PATH`: контейнер пересоздаётся, только
когда изменился образ (digest закреплён в `prod.yml`), скрипт или настройки сервиса. Если пересоздание всё же нужно во время копирования,
`stop_grace_period: 60s`: демон гасит rclone, снимает блокировку и пишет в status.json «прервано выкладкой»; после старта копирование
продолжается сразу (`rclone copy` докопирует недостающее). Проверка после деплоя: `docker inspect -f '{{.State.StartedAt}}' $(docker compose ps -q offsite-backup)`
не меняется между выкладками без правок `infra/offsite`. Ручной `docker compose` без `deploy.sh` берёт файл из релиза (прежнее
поведение) — для прода пользуйтесь `deploy.sh` и `rollback.sh`. Тест — `infra/deploy/tests/offsite-survives-deploy-test.sh`.
ClickHouse (`quiet.xml` из каталога релиза) пересоздаётся на каждой выкладке, как раньше: наружу он не смотрит. Caddy — нет, ниже.

**Вход (80/443) при выкладке не закрывается (DEPLOY-DOOR-1).** Причина прежних ~100 с «connection refused»: `Caddyfile.prod` монтировался из
каталога релиза, путь менялся на каждой выкладке, compose пересоздавал Caddy — старый контейнер уже удалён, а новый ждёт healthy апстримов.
Теперь файл монтируется из постоянного каталога `/opt/rt/ops/caddy` (создаёт сам скрипт, руками на сервере делать ничего не нужно), и
`deploy.sh`/`rollback.sh` действуют так (`lib.sh`: `caddy_validate`, `up_stack`, `caddy_apply`):

| Что изменилось в релизе | Что происходит с Caddy | Сколько вход не отвечает |
|---|---|---|
| ничего в определении и `Caddyfile.prod` | контейнер не трогается | 0 |
| только `Caddyfile.prod` | `caddy validate` до дампа и миграций (не прошёл — выкладка остановлена, ничего не тронуто), затем `caddy reload` без перезапуска | 0 |
| образ или определение сервиса `caddy` (`base.yml`/`prod.yml`, домены) | пересоздаётся **последним шагом**, когда `crm-api`, `erp-backend`, `cabinet-web` уже healthy | секунды: остановка (до 10 с, если открыты долгие соединения) и старт; ожидаемо до 15 с |

Пока пересоздаются бэкенды, вход открыт: на их маршрутах — `502` от Caddy (раньше был отказ соединения), предупреждение `maintenance.json`
отдаётся как обычно. Апстрим не стал healthy за 360 с (`RT_UPSTREAM_WAIT`) — выкладка падает, прежний Caddy продолжает отвечать.
**Первая выкладка этой версии** пересоздаёт Caddy один раз (меняется монтирование), последним шагом. Откат на релиз до DEPLOY-DOOR-1 тоже
пересоздаёт его один раз, последним. Ручной `docker compose up`/`make up-prod` без `deploy.sh` берёт `Caddyfile` из `/opt/rt/ops/caddy` —
новый файл туда кладёт только `deploy.sh`/`rollback.sh`.

**Откат** проверку `Caddyfile` не считает препятствием: строка `ВНИМАНИЕ`, и откат идёт дальше — этот релиз уже работал.

**Сбой на последнем шаге** (`reload` отклонён или не ответил за 60 с, Caddy не поднялся, кончился диск). Бэкенды к этому моменту уже новые, а
`current_tag` — ещё прежний. В `auto-deploy.log` — `"result":"failed-before-switch"` (название шире смысла: не переключён `current_tag`),
причина — в конце `auto-deploy.deploy.log` (`Caddy не применил конфигурацию релиза`). Тик повторяет ту же версию каждые 10 минут (миграции
повторно ничего не меняют), на третий раз — `gave-up` и sha в `failed_tags`. Что делать: прочитать причину (`df -h`, `docker compose … logs caddy`),
устранить и либо дать тику повторить, либо запустить `/opt/rt/releases/<новый sha>/infra/deploy/deploy.sh <новый sha>`; версию с негодным
`Caddyfile` заменить исправленной.

**Вход не поднялся (80/443 не отвечают).** Сначала пауза: `touch /opt/rt/state/auto-deploy.paused`. Затем `cat /opt/rt/state/current_tag`:

- **уже новый sha** — обычный откат: `/opt/rt/current/infra/deploy/rollback.sh`;
- **всё ещё прежний sha** — `rollback.sh` без аргумента **нельзя** (откатит на версию раньше работавшей), `deploy.sh` прежнего релиза тоже
  нельзя. Поднимается только Caddy из релиза, записанного в `current_tag`:
  ```
  cd /opt/rt; tag=$(cat state/current_tag)
  install -m 644 releases/$tag/infra/caddy/Caddyfile.prod ops/caddy/Caddyfile   # вернуть Caddyfile этого релиза
  RT_IMAGE_TAG=$tag docker compose -f releases/$tag/infra/compose/base.yml -f releases/$tag/infra/compose/prod.yml \
    --env-file .env.prod up -d --no-deps caddy
  ```

Когда вход отвечает и причина устранена — `rm /opt/rt/state/auto-deploy.paused`.

**«Каталог … недоступен для записи»** — `/opt/rt/ops` или `ops/caddy` принадлежат не пользователю `deploy` (обычно их создал root, когда
`docker compose` запускали без `deploy.sh`): выкладка останавливается до изменений; вернуть владельца — `chown -R deploy: /opt/rt/ops` от root.

**Замер.** От проверки `Caddyfile` до конца smoke раз в секунду спрашиваются `127.0.0.1:80` и `:443` (`/__door`, отвечает сам Caddy). Итог —
строка «вход на 80/443 не отвечал: N с» в журнале выкладки, `state/door_closed_s` и поле `door_closed_s` строки `auto-deploy.log`
(выкладка и автооткат складываются). Больше 15 с (`RT_DOOR_WARN_S`) — строка `ВНИМАНИЕ`; выкладку это не роняет и не откатывает. Строку
журнала пишет `auto-deploy.sh` прежнего релиза, поэтому на первой выкладке этой версии поля в ней ещё нет — только `door_closed_s` и журнал.

**Журналы уходящей версии.** Перед `up` пишутся в `/opt/rt/state/logs/<время UTC>-<прежний тег>/<сервис>.log.gz`: Caddy — весь журнал,
остальные — ошибки и предупреждения с 20 строками следом (не больше 5 МБ на сервис до сжатия). Хранятся 10 сохранений и не больше 200 МБ
(`RT_LOG_KEEP`, `RT_LOG_MAX_MB`). Langfuse и ClickHouse не сохраняются; токены, пароли, e-mail и телефоны маскируются (имена людей в тексте
ошибок остаться могут). Читать: `ls /opt/rt/state/logs`, `zcat /opt/rt/state/logs/<каталог>/caddy.log.gz | tail -n 50`.

### 2.1. Суточный цикл, окно выкладки и предупреждение о плановом обновлении (DECISIONS 2026-11-23, 2026-11-24)

- **Режим работы (с 2026-12-11, DECISIONS 2026-12-11 «режим активной разработки и выкладки» и «ускорение цикла»).** Работа, слияния и выкладка идут в любое время суток,
  красный CI чинится сразу; тихих часов и окна «не позже 02:00» нет. Остаются приёмка на стенде и отметка `stand-ok` на точной версии, автооткат, правила безопасности.
  Дневная выкладка: предупреждение 3 минуты — только для версий с миграциями при работающих людях, остальные выкладываются без предупреждения (п. 5 выше).
- **Очередь выкладок.** С ВЫКЛ-3 выкладку ведёт таймер сервера (с 2026-12-11 в любое время суток: без миграций — сразу, с миграциями — сразу или после баннера на 3 минуты); ждущие одобрения ручные запуски группу не держат, а первый шаг
  `prepare` отменяет устаревшие. Образы собирает `images.yml` сразу после зелёного CI, к ночи они обычно готовы.
- **После выкладки** — проверка на чтение: контейнеры `healthy`, миграции применены, ошибок в логах за 10 минут нет, ключевые сценарии
  (вход, «Главная», ссылка КП) отвечают; при сбое — откат (§3).
- **Проход глазами и «марафет»** (владелец 2026-11-24): после выкладки — ключевые экраны Платформы и Cabinet на 1512×982 (14-дюймовый ноутбук),
  1280, 1440 и 390 по стандарту интерфейса (`docs/architecture/ui-standard.md`): наезды, слипшиеся блоки, кривой текст, устаревший контент,
  жаргон, лишние сведения, визуальный шум; снимки — `docs/screens/polish-<дата>/`, находки — первым блоком плана следующего дня.
- **Дневная выкладка (с ВЫКЛ-2)** идёт сама тиками раз в 10 минут, см. «Как запускается деплой»: прежние «тихие часы» отменены.
- **Срочное исправление** (ошибка, инцидент или тупик на проде, блокирующий работу сейчас) — в любое время. Путь: ветка от
  выложенного кода (`git switch -c fix/<что> $(ssh app cat /opt/rt/state/current_tag)`), PR в `main`; затем Actions → Deploy → Run workflow,
  `action` = `deploy`, `ref` = sha слитого исправления (он должен входить в `main`). Предупреждение — как ниже, с `urgent`.
- **Предупреждение за 30 минут.** Платформа и Cabinet опрашивают `/maintenance.json` (Caddy отдаёт его из `/opt/rt/maintenance/`,
  каталог создаёт `deploy.sh`, в Caddy он смонтирован только на чтение, `Cache-Control: no-store`; нет файла — баннера нет). Пишет файл
  `scripts/maintenance-notice.sh`; **выкладка сама удаляет его после успешного smoke (и после автоотката)** (шаг «Снять предупреждение…» в `deploy.yml`).
  Баннер виден с `starts_at − 30 мин` до `starts_at + minutes`, скрывается на 10 минут, за 5 минут до начала возвращается; окно
  «Платформа обновлена» после выкладки остаётся как есть.

```bash
# для ручной дневной выкладки; баннер ставит таймер сервера сам (`auto-deploy.sh`) (время ташкентское; прошло — значит завтра; по умолчанию 3 минуты, planned):
ssh deploy@<VPS 1> 'bash -s set 19:15' < scripts/maintenance-notice.sh
ssh deploy@<VPS 1> 'bash -s set 14:40 5 urgent' < scripts/maintenance-notice.sh   # «Срочное исправление», 5 минут
ssh deploy@<VPS 1> 'bash -s show' < scripts/maintenance-notice.sh
ssh deploy@<VPS 1> 'bash -s clear' < scripts/maintenance-notice.sh                # отмена, если выкладку отложили
```
  Формат файла: `{"starts_at":"2026-11-23T19:15:00+05:00","minutes":3,"kind":"planned"}`. Тест скрипта — `scripts/tests/maintenance-notice-test.sh`
  (входит в `make deploy-check`). Если выкладку отложили или откатили — `clear` вручную: откат файл не снимает.

### Номера заявок ЗВ/ПР после выкладки (ERP-09, W16-D1-2)

Миграция `sales/0008_backfill_deal_numbers` выдаёт номера сделкам, которые уже есть в базе, а новым сделкам номер
выдаёт код (`Deal.save`). Сделка, созданная **старым кодом** между миграцией и стартом новых контейнеров (портал,
передача из CRM в эти секунды), остаётся без номера: в API и событиях у неё запасной `D-<id>`. После выкладки проверить:

```bash
docker compose exec erp-backend python manage.py shell -c \
  "from crm.models import Deal; print(Deal.objects.filter(number_seq__isnull=True).count())"
```

Не ноль — догнать той же функцией миграции (идемпотентно: сделки с номером не трогает; запускать, когда новые заявки
не создаются, — функция ставит счётчик года на последний выданный NNN):

```bash
docker compose exec erp-backend python manage.py shell -c \
  "import importlib; from django.apps import apps; \
   importlib.import_module('sales.migrations.0008_backfill_deal_numbers').backfill(apps, None)"
```

Повторная проверка — `0`. Номер приходит в CRM с ближайшим событием по сделке (`deals.erp_number`).

### Django admin ERP и машинный API ERP — без внешнего маршрута (S0-5)

Caddy (`no_erp_internal` в `Caddyfile.prod`/`Caddyfile.dev`) отвечает 404 на `/api/integration`, `/api/integration/*`, `/admin`, `/admin/*`
домена ERP; через домены Cabinet и Платформы эти пути до `erp-backend` тоже не доходят (маршруты только `/api/portal/*`, `/media/*` и SPA/BFF).
`/api/v1/admin/...` (API шаблонов писем и т. п.) — это API ERP, снаружи оно, как весь служебный API, не публикуется (следующий
раздел). Smoke деплоя (`infra/deploy/smoke.sh`) и `make deploy-check` (`infra/deploy/tests/caddy-edge-test.sh`) проверяют это.

### Что отвечает снаружи на доменах CRM и ERP (SEC-AUTH-1)

Сотрудники работают только через Платформу, поэтому на доменах CRM и ERP опубликовано лишь перечисленное; остальной API — 404,
адреса старых экранов — 302 в Платформу. BFF, CRM и EDS ходят в CRM и ERP по сети compose и от прокси не зависят.

| Домен | Маршрут | Кому нужен |
|---|---|---|
| CRM | `/api/v1/leads/web`, `/api/v1/leads/web/token` | форма «Запрос» кабинета и сайта |
| CRM | `/telegram/webhook` | Telegram (секретный заголовок) |
| CRM | `/health`, `/ready` | проверки выкладки и наблюдения |
| ERP | `/api/v1/public/*` | ссылки на КП и документы из писем |
| ERP | `/media/*` | логотипы и картинки на этих страницах (только публичные пути) |
| ERP | `/health`, `/health/` | проверки выкладки и наблюдения |

Новый внешний маршрут — строка в обоих Caddyfile (`@public`, `@public_api`), в `caddy-edge-test.sh` и в этой таблице.

Тело запроса на всех четырёх доменах — не больше 30 МиБ (сниппет `body_limit`), фото профиля — прежние 1200 КБ; больше — 413.
Самая большая законная загрузка — 25 МиБ; поднимаете предел в бэкенде выше — поднимите и здесь.

* **Кто ходит в `/api/integration`.** Только CRM и коннекторы — по внутренней сети compose, `http://erp-backend:8000` (адрес подставляет
  «Подключить ERP»; `crm-erp-pairing.md`). Внешний адрес ERP в «Подключениях» для этого не годится — он даст 404. Сопряжение CRM с ERP
  на **другом сервере** требует внутренней связи между серверами (частная сеть/VPN, адрес ERP — частный IP или имя без точки; ADR-0009 это
  допускает, внешний `https://erp…` для `/api/integration` — нет).
* **Попасть в Django admin (Unfold).** Обычный путь — из Платформы: «Подключения» → «ERP» → «Открыть консоль: панель базы»
  (`https://<Платформа>/console/erp/admin/`, раздел «Служебная консоль через Платформу» ниже). Аварийный путь — SSH-туннель к контейнеру `erp-backend` (порт наружу не публикуется), на VPS 1 из каталога релиза:
  ```bash
  # 1) адрес контейнера erp-backend в сети compose
  docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(docker compose … ps -q erp-backend)"
  # 2) на своей машине (подставьте адрес из п. 1)
  ssh -L 8000:<адрес контейнера>:8000 deploy@<VPS 1>
  ```
  Откройте `http://localhost:8000/admin/` (`localhost` разрешён в `ALLOWED_HOSTS` и `CSRF_TRUSTED_ORIGINS` ERP). Cookie сессии на проде
  помечены `Secure`: Chrome и Firefox принимают их на `http://localhost`, Safari может не принять (используйте другой браузер или команду ниже).
  Закончив, закройте туннель.
* **Команды без браузера:** `docker compose … exec erp-backend python manage.py <команда>` (`shell`, `pairing_code`, `pairing_close_bootstrap`).
* **Повтор `dead`-доставок шины** — `manage.py bus_retry --all-dead --subscriber crm` либо действие админки (rt_bus → Delivery) через туннель:
  `docs/runbooks/rt-bus-erp.md`.
* **Откат на релиз до S0-5:** его Caddy ещё отдаёт `/admin/` и `/api/integration` наружу, поэтому smoke отката (404 на этих путях) будет красным,
  хотя откат выполнен; это ожидаемо, повторный деплой текущего релиза закрывает пути.

### Служебная консоль через Платформу (OPS-CONSOLE, DECISIONS 2026-11-03)

Через домен Платформы по пути открывается одна консоль — **панель базы ERP (Django admin)**:
`https://<Платформа>/console/erp/admin/`. Свой вход — учётка ERP суперпользователя или группы `system_engineers`. Под путём ERP живёт
по `ERP_CONSOLE_PREFIX=/console/erp` (`core/console_mount.py`, статика — `core/static_storage.py`); `PLATFORM_DOMAIN` — в `ALLOWED_HOSTS` ERP.
Новых поддоменов и портов нет.

Как устроено: перед каждым запросом к `/console/*` Caddy (`service_consoles` в `Caddyfile.prod`/`.dev`) спрашивает BFF
`GET /api/v1/consoles/erp/auth` (`forward_auth`): нет сессии Платформы — редирект на `/login`, не администратор (`admin: full`) или не
сменён временный пароль — 403, консоль выключена — 404; ответы BFF не кэшируются. Под `/console/erp` открыты только `admin/` и `static/`
(машинный API, шина и портал — 404 и в Caddy, и в ERP). CSP с `'unsafe-eval'` — только на пути консоли, остальной сайт — прежняя
строгая CSP. Первое открытие за 30 минут сессии — запись журнала аудита «Открыл служебную консоль» (Настройки → Журнал; в журнале BFF —
`console_open`).

**Изоляция cookie (общий origin с Платформой).** В ERP уходят только `sessionid` и `csrftoken` — cookie Платформы (`rt_pf_*`) и любые
другие Caddy не передаёт (`header_up Cookie`). Cookie консоли ставятся с `Path=/console/erp`: их переписывает сам ERP (слой ASGI знает
префикс запроса и ловит любую cookie, в том числе удаление при выходе; `SESSION_COOKIE_PATH` не годится — он общий с API и порталом без
префикса), Caddy — второй барьер (`header >Set-Cookie`). SPA Платформы эти cookie не видит и не шлёт. Остаточный риск общего origin
(XSS в интерфейсе Django admin затрагивает сессию Платформы) принят владельцем — DECISIONS 2026-11-03. Проверка — `make deploy-check`
(`infra/deploy/tests/console-edge-test.sh`) и `core/tests/test_console_mount.py` ERP.

**Отключить.** `PLATFORM_CONSOLES=` (пустое значение) в `/opt/rt/.env.prod`, затем `docker compose … up -d platform-bff`: BFF отвечает 404,
кнопка в «Подключениях» пропадает. Не задано — `erp`. Совсем убрать маршрут — откат `Caddyfile.prod` на релиз до OPS-CONSOLE.

Не через Платформу:
- **LiteLLM** — его интерфейс ставит cookie `token` с ключом администратора шлюза без `HttpOnly` и на `Path=/`; на общем домене её
  прочитал бы любой скрипт. Модели, ключи и расходы ведутся экранами Платформы («Модели ИИ», «Расходы»); интерфейс шлюза в аварии —
  SSH-туннель на порт 4000 контейнера `litellm`, как для Django admin выше.
- **RustFS** — без консоли (Q-OPS-CONSOLE-1): состояние — «Хранилище и бэкапы»; в аварии — `RUSTFS_CONSOLE_ENABLE=true` для `rustfs` и
  SSH-туннель на порт 9001 контейнера.
- **Langfuse** — с 2026-11-12 запущен; консоли через Платформу нет, вход — SSH-туннелем на `127.0.0.1:3000` VPS 1 (п. 2 выше).
- Полные консоли сервисов на отдельном поддомене — только с согласия владельца.

## 3. Откат

- **Код:** Actions → Deploy → Run workflow → `action` = `rollback` (откат ждёт одобрения владельца в `production-approval`;
  CI и сборка не нужны) или на VPS 1: `/opt/rt/current/infra/deploy/rollback.sh [sha]`. Поднимает
  предыдущий тег (`state/previous_tag`) с конфигурацией того релиза. **Миграции не откатываются**: откат безопасен, пока
  миграции отменяемого релиза обратно совместимы со старым кодом. Если нет — восстановление данных (п. 4) решает владелец.
- **Перед откатом отклоните (Reject) ожидающие одобрения деплои.** Rollback делит группу `deploy-production` с deploy: пока идёт
  выкладка, rollback встанет в очередь. Ждущие одобрения запуски группу не держат, но откатываем — значит, ждущие выкладки не нужны.
- **Откаченный sha не возвращается сам:** `rollback.sh` (и ручной `rollback` из Actions, и автооткат) записывает откатываемый релиз в `/opt/rt/state/failed_tags`; дневной тик и ночная выкладка его не берут, пока не появится новый коммит или владелец не запустит ручной `deploy` на него.
- **Автооткат:** неуспешный smoke ночной (и ручной) выкладки откатывает код сам; ручной rollback нужен, когда проблема нашлась позже.
- Предмиграционные дампы последних пяти деплоев — `/opt/rt/state/predeploy/<sha>-<время>/{crm,erp,eds}.dump`.

### 3.1. Если нужно откатить и схему (репетиция на стенде 2026-11-30)

Обычно не нужно: код откатывается без схемы (п. 3). Если владелец решил вернуть и схему:

1. **Сначала образ, потом схема.** Новый код на откатанной схеме не работает (на стенде `/me` давал 503 у всех) — значит, сначала
   `rollback` кода (п. 3), убедиться, что старый релиз отвечает, и только потом `alembic downgrade`.
2. **Только явные ревизии, не `-1`.** У ревизии-склейки две родительские ветки, и `alembic downgrade -1` падает с
   «Ambiguous walk». Цели берутся из `alembic history` в контейнере `crm-api`: сначала склейка (`downgrade <ревизия склейки>` до
   одной из веток), затем каждая ветка своей явной ревизией (`downgrade <ревизия>@-1`). Пример выпуска 2026-11-30: склейка
   `338feccfae7a`, ветки `d41a7c5e9b36` (личные строки прав) и `7d2e4a91c5f3` (`leads.reply_to`).
3. **Проверка после каждого шага:** для переноса прав — `python -m app verify-personal-rows` (0 расхождений) и `/me` сотрудников;
   связи `user_platform_roles` восстанавливаются из резервной таблицы миграции.
4. Повторное `alembic upgrade head` безопасно: на стенде перенос дал те же права, сверка — 0 расхождений.

### 3.2. Акты и окно «Отправка» (ERP `finance.0010_act_sent_to_client_at`, OUT-C)

- **Откат только кода** (штатный, п. 3): колонка остаётся. Акты, выпущенные прежней версией, отмечает следующая выкладка
  (`post_migrate` → `act_sending.mark_delivered_acts`): только те, по которым клиенту выдавалась ссылка. «Только выпустить»
  остаётся неотправленным.
- **Между `migrate` и `up`** ещё работает прежняя версия: выпущенный ею в эти минуты акт остаётся «не отправлен», хотя письмо
  ушло. Entrypoint на проде не мигрирует (`AUTO_MIGRATE=false`), поэтому сама отметка не доедет: после `up` выполните ещё раз
  `python manage.py migrate --noinput` в `erp-backend` (ничего не меняет в схеме, повторяет отметку).
- **Откат схемы до `finance 0009`** удаляет колонку, и повторный накат считает отправленными все выставленные, принятые и
  возвращённые акты — «только выпустить» по данным отличить нельзя. Поэтому **до** отката схемы сохраните список:
  `CREATE TABLE finance_act_unsent_keep AS SELECT id FROM finance_act WHERE sent_to_client_at IS NULL;`
  а **после** повторного наката верните признак тем, кому с тех пор ничего не выдавали, и удалите таблицу:
  `UPDATE finance_act SET sent_to_client_at = NULL WHERE id IN (SELECT id FROM finance_act_unsent_keep) AND id NOT IN
  (SELECT act_id FROM portal_documentlink WHERE act_id IS NOT NULL);` `DROP TABLE finance_act_unsent_keep;`

## 4. Бэкапы и восстановление

- **WAL-архив и восстановление на момент времени (S0-3, ADR-0017):** `postgres` на VPS 2 непрерывно шлёт журнал транзакций (`archive_timeout` 60 с → RPO ≤ 5 мин)
  в бакет `wal` RustFS на VPS 1, сервис `walg` ежедневно делает базовую копию (21:00 UTC), хранит 14 дней, при заданном `BACKUP_EXT_*` копирует архив во внешнее S3
  и раз в месяц проверяет восстановление; сбой виден как `unhealthy` у контейнера `walg`. Восстановление на любой момент последних 14 суток в отдельный контейнер —
  `infra/db/restore-pitr.sh --target-time "YYYY-MM-DD HH:MM:SS+00"`. Подробно (включение, где лежат копии, переключение, ключ `WAL_ENC_KEY`, ротация,
  заполнение бакета) — `docs/runbooks/backup-pitr.md`. Ежедневный `pg_dump` ниже остаётся вторым рубежом.
- **Внешняя копия на Яндекс Диске компании или Google Drive (OPS-GDRIVE, OPS-YADISK):** сервис `offsite-backup` на VPS 1 раз в сутки (23:00 UTC) копирует архив WAL-G
  (базовые копии и WAL за 14 суток, уже зашифрованные) в папку общего диска Google; итог — строка «Внешняя копия бэкапов» в «Состоянии системы».
  Провайдер и доступ (пароль приложения Яндекса «Файлы» или ключ Google) админ вводит в Платформе — на сервер ничего не кладут;
  аварийно — `OFFSITE_PROVIDER` и для Google ключ `/opt/rt/secrets/gdrive-sa.json` с `OFFSITE_GDRIVE_FOLDER_ID` в `.env.prod`. Без
  настройки копия «не настроена», остальное работает. Ключ S3 сервиса (`S3_OFFSITE_*`) деплой создаёт сам (`ensure-secrets`).
  Включение, диагностика, восстановление и учения — [`offsite-gdrive.md`](offsite-gdrive.md).
- **Расписание:** контейнер `backup` на VPS 2 ежедневно в 22:00 UTC (03:00 Ташкент) делает `pg_dump` каждой базы, проверяет читаемость
  (`pg_restore -l`), хранит `BACKUP_KEEP_DAYS` (14) дней в `/var/backups/rt/<UTC-штамп>/`, выгружает в бакет `backups` RustFS
  на VPS 1 (ежедневно) и **зашифрованную** (AES-256, `BACKUP_ENC_PASSPHRASE`) копию во внешнее S3-хранилище (раз в неделю,
  `BACKUP_EXT_DAY`). Адрес и ключи внешнего хранилища — переменные `BACKUP_EXT_*`; провайдера выбирает владелец.
- **Сейчас:** `infra/deploy/backup-now.sh [--ext]` на VPS 2.
- **Статус в CRM:** «Внешние сервисы» → «Хранилище резервных копий» читает бакет `backups` RustFS (M5-CRM-01); нет копии за 26 ч — инцидент и оповещение. Подробно — `docs/runbooks/crm/backup-restore.md`.
- **Проверка восстановления** (раз в неделю и после любых изменений бэкапа): `infra/db/restore-check.sh [каталог]` на VPS 2 — разворачивает
  каждый дамп во временную базу, считает таблицы, проверяет `vector` в `crm`, удаляет базу. Боевые базы не затрагиваются.
- **Восстановление боевой базы** (остановка записи обязательна):
  ```bash
  # VPS 1: остановить приложения, ходящие в базу
  docker compose -f … stop crm-api crm-bot crm-worker crm-mcp-kb crm-mcp-crm crm-mcp-docs erp-backend erp-mcp erp-worker erp-worker-ai erp-beat
  # VPS 2: пересоздать базу и залить дамп (пример для erp)
  docker exec -u postgres rt-db-postgres-1 psql -U postgres -c 'DROP DATABASE erp' -c 'CREATE DATABASE erp OWNER erp_app'
  docker exec -i -u postgres rt-db-postgres-1 pg_restore -U postgres -d erp --no-owner --role=erp_app < /var/backups/rt/<штамп>/erp.dump
  # VPS 1: запустить приложения (deploy.sh <текущий sha> или rollback.sh), smoke
  ```
  Для `crm` после восстановления проверьте, что расширение `vector` на месте (`restore-check.sh` это делает). Внешнюю копию сначала
  расшифровать: `openssl enc -d -aes-256-cbc -pbkdf2 -in crm.dump.enc -out crm.dump -pass env:BACKUP_ENC_PASSPHRASE`.
- Файлы клиентов (RustFS на VPS 1, том `s3_data`) этим бэкапом **не** покрыты — только базы. Копирование бакетов вне VPS 1 — хвост (стратегия A2,
  внешнее хранилище даёт владелец).
- **Файлы ERP — в бакетах RustFS** (S0-1): PDF КП, договоров, счетов, актов, сканы и загрузки портала — `erp-private`; картинки каталога,
  логотипы, аватары — `erp-public`; временные — `erp-temp`. Тома `erp_media` и папки `/app/media` с файлами в контейнерах ERP нет: потеря
  тома `s3_data` = потеря файлов ERP, поэтому бакеты `erp-*` входят в будущую копию вне VPS 1 наравне с `backups`. Порт RustFS наружу не открыт
  (только внутренний IP для VPS 2), браузер в него не ходит: приватные файлы ERP отдаёт потоком (после проверки доступа), публичные
  картинки — Django по `/media/*` доменов ERP и Cabinet. Запуск ERP без `MINIO_ENDPOINT`/`MINIO_ACCESS_KEY`/`MINIO_SECRET_KEY` вне
  `DJANGO_DEBUG=true` останавливается с `ImproperlyConfigured` (молча писать на диск контейнера нельзя). Ключ у ERP свой — `S3_ERP_*`, только бакеты
  `erp-*` (раздел «Ключи S3 на сервис» ниже). Проверка: `docker compose … exec erp-backend sh -c 'ls /app/media | wc -l'` — 0; листинг бакета —
  `infra/deploy/tests/s3-keys-live-test.sh` (там же проверка, что чужие бакеты закрыты).
- **Что публично в `/media`, что нет** (S0-9): `/media/*` доменов ERP и Cabinet отдаёт только белый список ключей `erp-public` — аватары (`users/<id>/avatar`),
  логотипы компаний (`companies/<id>/logo`) и профиля документов (`companies/<id>/doc-profile/logo`: печатается в КП и договорах, показывается в кабинете),
  логотипы производителей, фото товаров, иконки категорий. Всё остальное, включая **документы товаров** (`products/<id>/docs/*`, бакет `erp-private`), через
  `/media` не открывается (404): сотрудник скачивает документ товара через `GET /api/v1/catalog/products/{id}/download-document/{doc_id}/` (вход + видимость карточки).
- **Отдача файлов потоком** (S0-9): файл из RustFS читается порциями по 256 КиБ и сразу уходит клиенту — ни в память процесса, ни на диск он целиком не попадает
  (раньше скачивание 40 МБ занимало ≈ 3× размера в памяти Daphne). Заголовки `Content-Length` и `Content-Disposition` прежние. Про остаток — «Хвосты» в PR S0-9.

### Ключи S3 на сервис (S0-9, ADR-0013 п. 6)

Раньше ERP, CRM, Langfuse, WAL-G и бэкап ходили в RustFS одним ключом. Теперь у каждого свой пользователь и политика, корневой ключ знают только `rustfs` и `s3-init`:

| Сервис | Переменные `.env.prod` | Доступ |
|---|---|---|
| корень | `S3_ROOT_ACCESS_KEY`, `S3_ROOT_SECRET_KEY` | только RustFS и `s3-init` (создание бакетов, пользователей, правил) |
| ERP | `S3_ERP_*` (в контейнерах — `MINIO_ACCESS_KEY/SECRET_KEY`) | запись `erp-private`, `erp-public`, `erp-temp` |
| CRM | `S3_CRM_*` (в контейнерах — `S3_ACCESS_KEY/SECRET_KEY`) | запись `kb-sources`, `client-documents`, `tg-attachments`; в `backups` и `wal` — **только список** (статус бэкапа), из объектов `backups` — только перечень баз `<штамп>/SHA256SUMS` |
| EDS | `S3_EDS_*` (в контейнерах — `S3_ACCESS_KEY/SECRET_KEY`) | запись `eds-private` (документы EDS; файлы появятся с доменом, E3) |
| Langfuse | `S3_LANGFUSE_*` | запись `langfuse` |
| WAL-G (VPS 2) | `S3_WAL_*` → копия `WAL_S3_ACCESS_KEY/SECRET_KEY` | запись `wal` |
| бэкап дампов (VPS 2) | `S3_BACKUP_*` → копия `BACKUP_RUSTFS_ACCESS_KEY/SECRET_KEY` | запись `backups` |

- **Генерация.** `make-env-prod.sh init` создаёт все ключи случайными, на экран не печатает и дописывает недостающие в существующий файл. Копии для VPS 2
  (`WAL_S3_*`, `BACKUP_RUSTFS_*`) он выставляет равными `S3_WAL_*` и `S3_BACKUP_*` при каждом запуске; `extract-db` отдаёт на VPS 2 только их — корневого
  ключа и ключей ERP/CRM/Langfuse там нет. Только ключи S3, не трогая остальное (и не возвращая переменные VPS 2, убранные `drop-db-only`), создаёт
  `make-env-prod.sh s3-keys`; именно его вызывает `reset-prod.sh` (S0-8) на шаге 0. Четыре строки для VPS 2 из ключей сервисов печатает
  `make-env-prod.sh extract-s3` (работает и после `drop-db-only`; вывод — в файл, он содержит секреты).
- **Создание пользователей.** Одноразовый `s3-init` (`infra/s3/init.sh`, образ `rustfs/rc` с закреплёнными версией и digest) при **каждом** деплое: создаёт бакеты,
  обновляет политики `rt-<сервис>` и пользователей, удаляет пользователей, которых нет в списке, ставит правило `erp-temp` и проверяет матрицу доступа реальными запросами
  под ключом каждого сервиса (чужой бакет доступен, запись в `backups` у CRM открыта — деплой останавливается с ошибкой). Остальные сервисы ждут `s3-init`.
- **Обновление существующего прода** (`.env.prod` до S0-9): `make-env-prod.sh s3-keys` делает прежний `S3_ACCESS_KEY/S3_SECRET_KEY` корневым `S3_ROOT_*` (корень
  не меняется — RustFS и VPS 2 со старой копией ключа работают без перерыва), удаляет старые строки и генерирует ключи сервисов. Порядок: `s3-keys` → деплой (`s3-init` заведёт
  пользователей; ERP, CRM и Langfuse переходят на свои ключи) → `extract-s3 > /tmp/s3.env` → заменить такие же строки в `/opt/rt-db/.env.db` на VPS 2 → `db-up.sh`
  (WAL-G и бэкап переходят на свои ключи) → `shred -u /tmp/s3.env`. До этого VPS 2 ходит старым (теперь корневым) ключом — работает, но с лишними правами.
- **Ротация ключа сервиса.** Поменять `S3_<СЕРВИС>_SECRET_KEY` (или оба значения) в `.env.prod` →
  деплой (`s3-init` обновит пользователя, старый секрет перестаёт действовать сразу; смена идентификатора удаляет прежнего пользователя; ERP/CRM/Langfuse подхватят новый
  ключ при пересоздании контейнеров этим же деплоем) → для `wal` и `backup` дальше `extract-s3` → `.env.db` на VPS 2 → `db-up.sh`. Корневой ключ меняется так же, но требует
  перезапуска `rustfs`. Проверено на стенде: старый секрет — 403, новый — 200, лишний пользователь удалён.
- **Правило `erp-temp`**: объекты старше **1 суток** удаляются сервером (правило `rt-erp-temp-expire-1d` ставит `s3-init`; импорт правила заменяет набор целиком, повтор ничего не
  дублирует). Посмотреть: `docker compose … run --rm --entrypoint sh s3-init -c 'rc alias set r http://rustfs:9000 "$S3_ROOT_ACCESS_KEY" "$S3_ROOT_SECRET_KEY" >/dev/null; rc bucket lifecycle rule list r/erp-temp'`.
  Срабатывание зависит от сканера RustFS (проходит не мгновенно); в `erp-temp` лежит только промежуточное — важного там быть не должно.
- **Проверка доступа руками** (на стенде, после `up`): `infra/deploy/tests/s3-keys-live-test.sh <проект compose> <файл env>` — независимым клиентом (curl SigV4) проверяет, что
  ключом ERP нельзя читать `wal` и бакеты CRM, ключом CRM — бакеты ERP, а свои бакеты читаются.

## 5. Что где проверять

| Симптом | Куда смотреть |
|---|---|
| Сайт не открывается / нет сертификата | `docker compose … logs caddy` (до выкладки — `state/logs/`, п. 2); `door_closed_s` в `auto-deploy.log`; DNS, порты 80/443; лимит выпусков Let's Encrypt |
| `pg_dump-гейт` падает | доступ VPS 1 → VPS 2:5432 (`ufw`, `pg_hba`, `DB_INTERNAL_IP`, пароль роли), `docker logs rt-db-postgres-1` на VPS 2 |
| ERP/CRM не стартуют после деплоя | `docker compose … logs erp-backend crm-api crm-bot`; `ps` — какие контейнеры не healthy |
| Redis: ERP в журнале «Кэш (Redis) недоступен», сессии Платформы не работают, очередь стоит | «Redis: брокер и кэш раздельно» ниже: `docker compose … ps redis-broker redis-cache`, `logs`, `redis-cli ping` |
| Бэкап не создаётся | `docker logs rt-db-backup-1` на VPS 2, `/var/backups/rt/last_success`, healthcheck контейнера `backup` |
| WAL-архив: `walg` unhealthy, `archive command failed` | `docker inspect --format '{{json .State.Health}}' rt-db-walg-1`, `docker exec -u postgres rt-db-walg-1 rt-pitr status`, `docker logs rt-db-postgres-1` — `docs/runbooks/backup-pitr.md`, разделы 4–5 |
| Строка «Внешняя копия бэкапов» — сбой или «не настроено» | `docker compose … logs offsite-backup`, `exec offsite-backup sh /offsite/offsite-sync.sh --probe` — [`offsite-gdrive.md`](offsite-gdrive.md), разделы 1 и 3 |
| Не хватает памяти | `docker stats`; профили `observability` и `kb-ingest` не включать вместе |

Эскалация: владелец; агент Infra — правки compose/Caddy/скриптов через PR.

## Redis: брокер и кэш раздельно (S0-2)

Один Redis делили очередь задач, кэш, сессии Платформы и Langfuse; кэш без игнорирования ошибок ронял ERP вместе с собой. Теперь два экземпляра
(`infra/compose/base.yml`, лимиты памяти — `prod.yml`, `servers.md`), у каждого свой пароль:

| | `redis-broker` | `redis-cache` |
|---|---|---|
| Что хранит | брокер и результаты Celery ERP (БД 1), Channels ERP (БД 2), очереди Langfuse — BullMQ (БД 3, S0-9) | кэш Django, троттлинг DRF, блокировка входа, одноразовые `jti` SSO/привязки/MCP и метки 2FA ERP (БД 0); сессии BFF Платформы (БД 3) |
| Пароль (`.env.prod`) | `REDIS_BROKER_PASSWORD` | `REDIS_CACHE_PASSWORD` |
| Политика | `appendonly yes` (`everysec`), `noeviction`, `maxmemory` 128 МБ (`REDIS_BROKER_MAXMEMORY`) | `volatile-lru`, `maxmemory` 96 МБ (`REDIS_CACHE_MAXMEMORY`), RDB-снимок раз в 5 минут |
| Том | `redis_broker_data` (AOF) | `redis_cache_data` (снимок) |
| Лимит контейнера | 256 МБ | 192 МБ |

У всех ключей кэша есть срок жизни: вытесняются только ключи со сроком (`volatile-lru`); тест `core/tests/test_cache_resilience.py` не даёт записать в кэш ключ без срока.
Langfuse (BullMQ) требует `noeviction`, поэтому его очереди живут на `redis-broker` (БД 3, отдельно от Celery и Channels) — предупреждение «Eviction policy is volatile-lru» ушло.
Цена: очередь Langfuse делит с Celery лимит `maxmemory` брокера (128 МБ); при переполнении запись упрётся в `OOM` у обоих, а не потеряет данные молча. Следить за `used_memory`
брокера, пока Langfuse включают профилем `observability`; если очередь Langfuse разрастётся — поднять `REDIS_BROKER_MAXMEMORY` (и лимит контейнера в `prod.yml`).

**Что происходит при отказе `redis-cache`** (остановка, переполнение, сеть):

- ERP работает без кэша: ответы API 200, в журнале `erp-backend` одно предупреждение «Кэш (Redis) недоступен, ERP работает без кэша» раз в 30 секунд (и «снова доступен»
  при восстановлении); первые секунды запросы чуть медленнее (таймаут подключения 1 с, затем 5 секунд ERP вообще не обращается к кэшу). Троттлинг и блокировка входа по числу
  попыток на это время пропускают запросы; пароль и код 2FA проверяются как обычно. `/health/` ERP остаётся 200, `healthy` контейнера не меняется: `erp-backend` ждёт кэш только
  по запуску (`service_started`), на его отказ не перезапускается. Поле `queue_alive` health интеграции теперь про брокер, а не про кэш.
- Вход по SSO из CRM, привязка ERP к CRM по доказательству и вызовы `erp-mcp` — **отказ, а не пропуск**: одноразовый `jti` негде запомнить. SSO отвечает 503
  `SSO_TEMPORARILY_UNAVAILABLE` с текстом «Проверка одноразового токена временно недоступна… Повторите попытку через минуту» (токен не погашен, живёт свои 60 с); второй шаг входа с 2FA — 503
  `2FA_TEMPORARILY_UNAVAILABLE`; MCP и привязка — 503 `SERVICE_TEMPORARILY_UNAVAILABLE`. Вход по паролю без 2FA работает.
- Платформа: сессии лежат в `redis-cache`, поэтому вход и все запросы с сессией дают 503 `BACKEND_UNAVAILABLE` (не 500), `/api/v1/health` — `degraded` с `redis: fail`;
  после возврата кэша сессии, не вытесненные и не потерянные с ним (снимок раз в 5 минут, при полной потере — вход заново), снова работают.

**Что при отказе `redis-broker`:** задачи Celery не ставятся и не берутся (письма, PDF, импорты, доставка вебхуков в CRM — ERP при этом отвечает на запросы, но `queue_alive=false`,
интеграционный `/health` 503); события в журнале `IntegrationWebhookEvent` не теряются (повторная постановка — beat). После рестарта очередь на месте (AOF).

**Диагностика:**

```bash
cd /opt/rt/current/infra/compose
dc() { docker compose -f base.yml -f prod.yml --env-file /opt/rt/.env.prod "$@"; }
dc ps redis-broker redis-cache                                   # оба healthy
dc exec redis-broker redis-cli info memory | grep -E 'used_memory_human|maxmemory_human'   # пароль подставляет REDISCLI_AUTH
dc exec redis-broker redis-cli -n 1 llen default                 # длина очереди default (ai, pdf, imports — те же llen)
dc exec redis-broker redis-cli info persistence | grep aof_       # aof_enabled:1, aof_last_write_status:ok
dc exec redis-cache redis-cli info stats | grep evicted_keys     # вытеснения: рост = кэш мал, поднять REDIS_CACHE_MAXMEMORY и лимит
dc exec redis-cache redis-cli -n 0 dbsize
dc logs --since 10m erp-backend | grep -E 'Кэш \(Redis\)'      # предупреждения ERP о кэше
```

Кэш можно очистить без последствий (кроме выхода всех из Платформы и забытых меток `jti` на 10 минут): `dc exec redis-cache redis-cli flushall`. Брокер — **нет**: `flushall` на нём теряет очередь.
Старый том `rt-platform_redis_data` и контейнер `redis` после перехода не нужны: контейнер уберёт `--remove-orphans`, том — `docker volume rm rt-platform_redis_data` (на проде данных в нём нет — сброс по S0-8).

## Платформа (INF-P0-5)

Единое рабочее место сотрудника (`apps/platform`): BFF `platform-bff` (FastAPI, `redis-cache` БД 3 — сессии) и статика `platform-web`
за тем же Caddy, домен `platform.railtech.uz`. Нового секрета и базы у Платформы нет. Образы `rt-platform-bff`, `rt-platform-web`
собирает тот же `deploy.yml` (тег = sha), на VPS 1 они занимают ≈ 256 МБ + 64 МБ (лимиты в `prod.yml`).

> **Внимание.** После слияния INF-P0-5 ЛЮБОЙ деплой (в том числе не связанный с Платформой) остановится в `deploy.sh`, пока в
> `/opt/rt/.env.prod` нет `PLATFORM_DOMAIN`. Если `PLATFORM_DOMAIN` задан, а DNS-записи нет, деплой покраснеет на smoke после `up`
> (сервисы при этом работают). Поэтому порядок такой: A-запись, затем строка в `.env.prod`, затем деплой.
> Caddy ждёт `healthy` у всех сервисов, включая `platform-bff` и `platform-web`: не стартовавший образ Платформы не даст Caddy
> подняться и уронит ВСЕ домены, а не только Платформу.

**Перед первым деплоем Платформы (владелец):**

1. **DNS.** A-запись `platform.railtech.uz` → публичный IP VPS 1 (как у `crm.`, `erp.`, `cabinet.`). Сначала запись, потом деплой: без неё
   Caddy не пройдёт проверку Let's Encrypt, а повторы быстро упираются в лимит выпусков. Проверка: `dig +short platform.railtech.uz`.
2. **Переменная.** В `/opt/rt/.env.prod` на VPS 1 добавить строку: `echo 'PLATFORM_DOMAIN=platform.railtech.uz' >> /opt/rt/.env.prod`
   (повторный `make-env-prod.sh init` тоже допишет её, но вернёт и переменные VPS 2 — после него нужен `drop-db-only`, см. §1.2).
   `deploy.sh` останавливается с понятным сообщением до pull и миграций, пока строки нет. `PLATFORM_SESSION_TTL_HOURS` (часы жизни сессии, по умолчанию 12) —
   необязательна, закомментирована в примере.
   Так же необязательны `PLATFORM_ERP_REFRESH_COOKIE` (имя refresh-cookie ERP, по умолчанию `refresh_token`) и `PLATFORM_LOGIN_RATE_PER_MINUTE`
   (неудачных попыток входа в минуту, по умолчанию 10), `PLATFORM_CRM_TIMEOUT_SECONDS` (таймаут CRM в BFF, по умолчанию 5) и
   `PLATFORM_TRUSTED_PROXIES` (прокси, которым BFF верит в `X-Forwarded-For`; по умолчанию частные сети compose).
   `PLATFORM_COOKIE_SECURE` на проде не настраивается: `prod.yml` жёстко ставит `true`, на http-стенде
   `dev.yml` ставит `false`.
   Если перед Caddy появится CDN или прокси (например, Cloudflare), настройте в Caddy `trusted_proxies` (иначе весь трафик придёт с одного адреса) и сузьте
   `PLATFORM_TRUSTED_PROXIES` до подсети compose: иначе IP-лимит входа начнёт блокировать всех сотрудников разом.
3. **GitHub environment `production`** — ничего обязательного; необязательная Variable `PLATFORM_DOMAIN` (§1.4) нужна, только если
   домен отличается от `platform.railtech.uz`: по ней smoke с раннера ходит на Платформу.
4. **Деплой** — обычный (§2): Actions → Deploy → `ref` = `main`, `action` = `deploy`. Не запускать, пока в `main` вливается PR (§6, гонка).

**Проверка после деплоя:**

- `curl -fsS https://platform.railtech.uz/api/v1/health` — ответ `200` и `"status":"ok"`: BFF видит `redis-cache`, CRM `/health` и ERP `/health`.
  `"status":"degraded"` при живых CRM и ERP — смотреть в теле поле `checks` (`redis`, `crm`, `erp` — `ok`/`fail`; схема `Health` в
  `packages/contracts/openapi/platform-bff.yaml`), затем `docker compose … logs platform-bff` и `docker compose … ps` (`platform-bff`,
  `platform-web` — `healthy`). BFF отвечает `200` всегда, `degraded` не ошибка запуска, но smoke деплоя считает его сбоем.
- `https://platform.railtech.uz/` открывает страницу каркаса «Платформа — каркас P0» (до фазы P1 входа нет); `/mcp/x` снаружи — 404.
- Сертификат выпущен автоматически (Caddy); при сбое — `docker compose … logs caddy`, DNS, порты 80/443.

**Откат.** `rollback.sh` берёт список сервисов из compose релиза, на который откатываемся: откат на тег до Платформы убирает её
контейнеры (`--remove-orphans`) и не проверяет её домен; на тег с Платформой — тянет оба образа и проверяет `/api/v1/health`.
Smoke с раннера в задании `rollback` устроен так же: домен Платформы добавляется к трём, если в `base.yml` релиза отката есть `platform-bff`.

**Сбой Платформы не должен лишать входа остальных (INF-P1-0).** Caddy зависит от `platform-bff` и `platform-web` по `service_started`,
не `service_healthy`: упавший BFF или SPA Платформы дают `502` только на её домене, CRM, ERP и Cabinet отвечают. `deploy.sh` и
`rollback.sh` поднимают стек функцией `up_stack` (`infra/deploy/lib.sh`): сначала всё, кроме Платформы, затем Платформа отдельно —
её сбой (даже ошибка запуска контейнера) только предупреждение в журнале. Итог по Платформе — четвёртый домен в smoke: деплой при
этом красный, CRM, ERP и Cabinet уже работают; чинить Платформу и повторить деплой (или `rollback.sh`).

## EDS — сервис документооборота (волна 12, E2)

Отдельный сервис `apps/eds` (FastAPI, SQLAlchemy 2, Alembic, Procrastinate; ADR-0015): образ `rt-eds`, три сервиса compose — `eds-api`, `eds-worker`,
`eds-migrate` (один образ; лимиты 256 МБ у `eds-api` и 768 МБ у `eds-worker` — с P4 воркер рендерит PDF писем на бланке, факт гейта C1 без рендера ≈ 110 и 95–100 МиБ — C1-G-8, `eds-migrate` одноразовый). **Внешнего маршрута нет**: Caddyfile.prod на EDS не ведёт
ни с одного домена, порты наружу не публикуются; сотрудники придут через BFF Платформы (этап D), системы — по шине `rt_bus`
(`http://eds-api:8000/bus/v1/events` внутри сети compose). Устройство и команды — `docs/systems/eds/README.md`.

**Что нужно на проде до первого деплоя с EDS** (всё — без значений в репозитории):

1. **VPS 1, `/opt/rt/.env.prod`.** `make-env-prod.sh init` на сервере дописывает недостающее и генерирует секреты (на экран не печатает): `DB_EDS_PASSWORD`,
   `EDS_ACCESS_SECRET`, ключ S3 `S3_EDS_ACCESS_KEY` / `S3_EDS_SECRET_KEY` (раздел «Ключи S3 на сервис»), секреты пар шины `RT_BUS_SECRET_CRM_EDS`,
   `RT_BUS_SECRET_ERP_EDS`, `RT_BUS_SECRET_EDS_ERP`, `RT_BUS_SECRET_EDS_PLATFORM_BFF`; пустой `RT_BUS_ENDPOINT_EDS` — переопределение адреса, нужно редко.
   Общий `PLATFORM_SSO_SECRET` уже есть (его проверяет и EDS: токен сотрудника с `aud=eds`). После `init` вернувшиеся переменные VPS 2 уберите `drop-db-only` (§1.2).
2. **VPS 2: база `eds` и роль `eds_app`.** Новый пароль надо передать на VPS 2: `make-env-prod.sh extract-db > …` (или вручную дописать `DB_EDS_PASSWORD` в
   `/opt/rt-db/.env.db`), затем под root `infra/deploy/db-up.sh` — он идемпотентно выполняет `infra/db/prod-init.sh` (роль `eds_app`, база `eds`, `REVOKE CONNECT` чужим
   ролям, `rt_backup` читает), пересобирает `pg_hba.conf` (строка `hostssl eds eds_app <внутренний IP VPS 1>/32`) и перечитывает конфигурацию. Новая переменная в окружении `postgres` пересоздаёт его контейнер — PostgreSQL перезапустится на секунды, приложения переподключатся.
   Бэкап (`DB_NAMES`), WAL-G и проверка восстановления уже включают `eds`. Проверка с VPS 1:
   `docker run --rm -e PGPASSWORD=… -e PGSSLMODE=require pgvector/pgvector:0.8.7-pg17 psql -h <DB_INTERNAL_IP> -U eds_app -d eds -c 'select 1'`.
3. **Бакет `eds-private` и ключ.** Ничего вручную: `s3-init` создаёт бакет и пользователя с политикой `rt-eds` (чтение и запись только `eds-private`) при каждом деплое и
   проверяет, что чужие бакеты ему закрыты. Если `S3_EDS_*` нет в `.env.prod`, compose не разбирается — `make-env-prod.sh s3-keys` дописывает ключ.
4. **Деплой** — обычный (§2). Порядок: pg_dump-гейт теперь снимает и `eds` (нет роли или базы — дамп падает и миграции не идут: это сигнал, что п. 2 не выполнен) →
   `eds-migrate` → `up` → ожидание `healthy` у `eds-api` и `eds-worker` (до 120 с каждый). Образ `rt-eds` входит в проверку базы CPU (`cpu-baseline-check.sh`) и в задание `cpu-image`.

**Проверка после деплоя.** `docker compose -f /opt/rt/current/infra/compose/base.yml -f /opt/rt/current/infra/compose/prod.yml --env-file /opt/rt/.env.prod ps eds-api eds-worker` —
оба `healthy`; изнутри сети: `docker compose … exec eds-api python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health').read())"` → `{"status":"ok",…,"checks":{"database":"ok"}}`.
Снаружи любые пути на всех доменах — 404 или ответ чужого сервиса: EDS в Caddy нет (проверяет `infra/deploy/tests/eds-prod-test.sh`, `make deploy-check`).
Очереди и шина: `docker compose … exec eds-api python -m app bus status` (метрики outbox, DLQ, inbox, подписчики); повтор `dead`/`failed` — `bus retry-dead`, `bus retry-inbox <id события>`.

**Порядок выкладки EDS и ERP (E5, EDS-03).** С волны 12 одобрение КП директором — только маршрут EDS: ERP после виз публикует
`quote.ready_for_approval` и ждёт `approval.decided`. EDS выкладывается **раньше или вместе с ERP** (один `deploy.sh` поднимает
оба); ERP без EDS принимает КП на согласование, но они остаются в `PENDING_APPROVAL` — событие лежит в outbox ERP до появления
подписчика `eds` и уходит после включения EDS (проверка — `bus status` у ERP). Откат EDS при работающей ERP с EDS-03 не делать.

**Сотрудники заведены до EDS (E7b, C1-G-3).** Сотрудники, созданные в CRM **до** появления подписчика `eds`, в проекции EDS не появляются
(вход — 403 `USER_NOT_PROVISIONED`); правка без изменений события не даёт. После деплоя с EDS выполнить на VPS 1:
`docker compose … exec crm-api python -m app republish-identity --dry-run` (счёт), затем `… republish-identity` (все сотрудники;
`--user-id N` — один). Команда публикует `identity.user.updated.v1` с полным снимком через outbox, повтор безопасен
(`docs/runbooks/rt-bus-crm.md`, «Действия» п. 5). На чистом проде, где EDS деплоится вместе с CRM до создания сотрудников, не нужна.

**Новый код EDS в каталоге ролей (W13-A2, `bus.manage`; автоматически с W13C-F4).** Права EDS — проекция из `identity.user.*`,
обмен SSO их не меняет; когда в `packages/contracts/platform-rbac.yaml` (`backend.eds`) меняется набор кодов, заведённые
сотрудники получают их только после переопубликации. **Обычно ручной шаг не нужен: воркер CRM (`crm-worker`) при старте сам
сравнивает отпечаток этой части каталога с записанным в `identity_catalog_state` и при изменении публикует
`identity.user.updated.v1` всем сотрудникам** (под advisory-блокировкой, один раз на изменение; в логе воркера
`eds_rights_republished`, при сбое — `eds_rights_republish_failed`, повтор при следующем старте). Проверка после деплоя: под
администратором Admin · Журнал интеграций (`/admin/bus`) показывает подписчиков EDS без плашки «EDS не дал доступ к журналу». Резерв
(воркер не стартовал, в логе сбой шины, нужно немедленно): на VPS 1 `docker compose … exec crm-api python -m app republish-identity
--dry-run` (счёт), затем `… republish-identity`; повтор безопасен (Q-W13-A2-3, решено в W13C-F4).

**Политика защиты данных для ИИ в EDS (PD-BIZ, DECISIONS 2026-11-03).** Политику («Деловая» / «Строгая») ведёт CRM
(«Настройки · Расходы на ИИ»), EDS держит проекцию из `uz.railtech.crm.ai_policy.changed.v1`. **Ручной шаг не нужен:**
воркер CRM (`crm-worker`) при каждом старте публикует текущее значение заново (в логе `ai_policy_republished`, при сбое —
`ai_policy_republish_failed`, повтор при следующем старте); повтор идемпотентен (EDS применяет снимок только новее
применённого). Пока в EDS событие ни разу не приходило, он ведёт себя как «Строгая» (сканы не читаются, маска полная), а на
«Расходах на ИИ» у администратора видно предупреждение «Документооборот ещё не применил политику…». Если оно не уходит
после выкладки (воркер не стартовал, EDS был недоступен): на VPS 1 `docker compose … exec crm-api python -m app
republish-ai-policy`; проверка — в базе EDS `SELECT pii_policy, pii_policy_at FROM docflow_settings` (`pii_policy_at` не пуст).

**Права CRM только из каталога, разделы в проекции EDS (D1-8, B-007/B-014).** Что меняется при выкладке: (1) миграция CRM
`base_role_by_matrix` пересчитывает базовую роль сотрудников с ролями Платформы по матрице (шаблон «Бухгалтер» без `crm.leads` из
`manager` становится `viewer`; права ERP и CRM не меняются, провижининг ERP не нужен); (2) миграция EDS `employee_sections` добавляет
`employees.sections` (пусто), а CRM начинает публиковать в `identity.user.*` поле `permissions.sections` (разделы модулей EDS и ERP) —
EDS по нему проверяет зону исполнителя резолюции (422 `assignee_zone_mismatch`). Порядок: **EDS (с миграцией) — раньше или вместе с
CRM** (один `deploy.sh` поднимает оба); старый EDS поле игнорирует, но тогда проекция останется без разделов. Переопубликация прав
**автоматическая**: отпечаток каталога в CRM теперь считается и по опубликованным разделам ролей (изменился), поэтому `crm-worker` при первом старте после выкладки сам публикует
`identity.user.updated.v1` всем сотрудникам (`eds_rights_republished` в логе). Проверка: в базе EDS
`SELECT count(*) FROM employees WHERE is_active AND sections = '{}'::jsonb` — после автопереопубликации у каждого активного сотрудника
с ролями есть хотя бы один раздел; `> 0` у тех, у кого роли есть, — выполнить `republish-identity`. Резолюция директора на тестовом
письме не даёт 422 `assignee_zone_mismatch`. Если даёт для всех (воркер не стартовал или в логе `eds_rights_republish_failed`, либо CRM выкатили раньше
EDS) — резерв: `docker compose … exec crm-api python -m app republish-identity` (повтор безопасен). До переопубликации проекция без
разделов зону не подтверждает — резолюция с исполнителями отклоняется, возврат и отказ работают.

**Права ERP при смене каталога (D2-1, B-073).** Так же сам: при старте `crm-worker` сравнивает отпечаток ERP-части каталога
(`identity_catalog_state`, ключ `erp_permissions`) и при изменении ставит провижининг всем активным сотрудникам с доступом к ERP
(лог `erp_rights_reprovisioned`, сбой — `erp_rights_reprovision_failed`; ждущая задача на сотрудника одна — дублей нет).
Резерв `docker compose … exec crm-api python -m app reprovision-erp` — когда после деплоя ERP была недоступна дольше
повторов задачи (≈10 мин, задачи провижининга ушли в сбой) или в карточках сотрудников остались ошибки синхронизации ERP
(`erp_sync`); повтор безопасен.

**Служебная запись во всех системах (RESP-2).** Признак `users.is_service` ведёт CRM; EDS получает его полем `is_service` снимка `identity.user.*` (колонка `employees.is_service`), ERP — полем провижининга (`accounts_customuser.is_service`). Миграции ERP (`accounts.0017`) и EDS (`4911cca19f5b`) — только добавление колонки с умолчанием «нет», обратимые. Ручной шаг не нужен: отпечатки каталога (`eds_permissions` и `erp_permissions`) изменились, поэтому первый старт `crm-worker` после выкладки сам переопубликует снимки всех сотрудников и перепровижинит сотрудников с доступом к ERP (в логе `eds_rights_republished`, `erp_rights_reprovisioned`); служебные записи получают признак тем же ходом. Резерв — `republish-identity` и `reprovision-erp` (выше). Проверка: в базе EDS `SELECT count(*) FROM employees WHERE is_service` равно числу служебных записей в CRM; в ERP `SELECT count(*) FROM accounts_customuser WHERE is_service` равно числу служебных записей с доступом к ERP. До переопубликации служебная запись в ERP и EDS ведёт себя как прежде (в списках есть).

**Должность сотрудника в ERP (SIGN-POS).** Провижининг ERP теперь несёт должность (`position_code`, `position`); отпечаток ERP-части
каталога поднят (`v`), поэтому `crm-worker` при первом старте после выкладки сам переотправляет провижининг всем активным
сотрудникам с доступом к ERP (лог `erp_rights_reprovisioned`). Проверка в базе ERP:
`SELECT count(*) FROM accounts_customuser u JOIN integration_crmusermapping m ON m.user_id = u.id WHERE u.is_active AND u.position = ''`
— у тех, чья должность в CRM «Сотрудники» задана, должно быть 0; `> 0` у такого сотрудника — резерв
`docker compose … exec crm-api python -m app reprovision-erp` (повтор безопасен). КП с подписью без должности после этого перерисовывать не нужно:
новые документы берут должность сразу, отправленные ранее не меняются.

**Откат.** `rollback.sh` на тег до EDS убирает его контейнеры (`--remove-orphans`) и не проверяет здоровье; на тег с EDS тянет `eds-api` и ждёт `healthy`.
Миграции Alembic EDS не откатываются (как у CRM и ERP). Сброс `reset-prod.sh` (S0-8) включает базу `eds` и бакет `eds-private`: список — `crm,erp,eds`, дамп `eds` обязателен, подтверждение на VPS 2 — ввод `crm,erp,eds`.

## 6. Первая установка 2026-10-21 — что пошло не так и как учтено

- **Старое на серверах.** На VPS 1 работали старый B2B (`b2b.railtech.uz`), GradeSentinel, системный Caddy и два self-hosted
  раннера GitHub, на VPS 2 — системный PostgreSQL 17. По решению владельца удалены без бэкапа (тестовые данные). Перенос
  старого прода (M5-ERP-01) больше не нужен.
- **Вход по паролю.** На VPS 1 `PasswordAuthentication yes` стоял в `/etc/ssh/sshd_config.d/50-cloud-init.conf` — он
  подключается раньше основного файла, правка `sshd_config` из §1.1 не действовала. Проверять итог `sshd -T | grep passwordauth`.
- **Внутренняя сеть.** Интерфейс `ens8`: VPS 1 — `10.0.0.3`, VPS 2 — `10.0.0.2` (это `APP_INTERNAL_IP` / `DB_INTERNAL_IP`).
  WireGuard `wg0` (`10.8.0.x`, порт 51820) остался от старой схемы, платформой не используется.
- **Гонка деплоя с мержем.** `workflow_dispatch` берёт `deploy.yml` с коммита `main` на момент запуска, а код — с `main` на момент
  старта job: PR, влитый между ними (17 с), дал релиз без нового файла. Не запускать деплой, пока в `main` вливается PR;
  кандидат в хвост — список файлов релиза в самом репозитории, а не в `deploy.yml`.
- **CPU без x86-64-v2** (QEMU 2.5+, хостер не меняет) — официальный LiteLLM и numpy ≥ 2.4 не стартуют. Решено в M5-INF-02
  (PR #123): свой образ LiteLLM на Debian, numpy < 2.4 в CRM, `cpu-baseline-check.sh` до миграций; ClickHouse/Langfuse на этих
  VPS недоступны (`docs/runbooks/servers.md`, «CPU прод-VPS»). Docling на проде не используется — база знаний принимает только
  Markdown (M5-CRM-02, PR #124).
- **Вебхук Telegram (временный обход, FIX-66).** При `TELEGRAM_MODE=webhook` и пустом `TELEGRAM_WEBHOOK_URL` CRM передавала
  Telegram пустой адрес — вебхук удалялся, бот молчал. С согласия владельца в `/opt/rt/.env.prod` вписано
  `TELEGRAM_WEBHOOK_URL=https://crm.railtech.uz/telegram/webhook`; после FIX-66 (адрес из `CRM_DOMAIN`) строку можно убрать.
- **Компания ERP руками (2026-10-21).** На чистой базе ERP не имела своей компании, а администратор из CRM упирался в тупик «не
  привязана к компании»: архитектор создал её в `manage.py shell`, `OWN_COMPANY_ID` и `PLATFORM_SSO_ENABLED=true` правились в
  `.env.prod`. Заменено мастером первого запуска ERP (FIX-65), автоопределением своей компании и SSO по умолчанию. На проде
  компания уже есть — мастер не покажется.
- **Не фильтровать службы по подстроке.** При удалении старых служб `grep grade` зацепил `apt-daily-upgrade` и
  `unattended-upgrades` — восстановлены; список служб смотреть глазами перед `disable`.

### Первый вход (владелец)

Единственное обращение к серверу — код мастера CRM из лога; дальше всё в браузере, без правок `.env.prod` и `manage.py shell` (FIX-65).

1. Код мастера первого запуска CRM (живёт 24 ч, пишется в лог один раз):
   `ssh deploy@176.101.56.141 'docker logs rt-platform-crm-api-1 2>&1 | grep setup_code_issued'`.
2. `https://crm.railtech.uz/setup` → код, e-mail и пароль первого администратора (пароль задаёт владелец, в логах и чате его нет).
3. **Подключить ERP — тоже в консоли админа CRM, без ssh.** «Подключения» → вкладка «ERP» → «Подключить ERP»: адрес уже подставлен
   (`http://erp-backend:8000` — внутренний сервис compose), код не нужен, вводится только пароль администратора. CRM и ERP читают один
   `.env.prod`, поэтому CRM сама доказывает ERP владение общим `PLATFORM_SSO_SECRET`, создаёт ключи, передаёт их ERP и сразу проверяет
   связь (ADR-0009, `docs/runbooks/crm-erp-pairing.md`). Это работает один раз: после первого сопряжения путь без кода закрыт навсегда;
   код из ERP (`manage.py pairing_code` или «Настройки → Интеграция с CRM») нужен только для ERP на другом сервере или для повторного
   подключения. Внешний адрес ERP в production — только `https://`.
   **Для пилота сопряжение ERP с CRM обязательно** (решение архитектора 2026-10-28, W18A-P1): письма ERP — КП, документы, вход
   и приглашение в кабинет — уходят только через почтовый сервис CRM, тело письма шифруется ключом пары, выведенным из секрета
   сопряжения (CONTRACTS §9.9). Без сопряжения ERP письма не передаёт: в журнале писем ERP — `MAIL_PAIR_SECRET_MISSING`.
   **Если ERP уже настроена через `.env`** (токены шва заданы руками, как на стендах до M3-ERP-05), окно «без кода» открыто, пока не было
   ни одного сопряжения: сначала сопрячь кодом или закрыть окно `docker compose exec erp-backend python manage.py pairing_close_bootstrap`
   (`docs/runbooks/crm-erp-pairing.md`, «Живой стенд…»).
4. «Пользователи» → себе включить доступ к ERP (`platform_access`). `PLATFORM_SSO_ENABLED=true` на проде уже по умолчанию.
5. В шапке CRM «Перейти в ERP». ERP на чистой базе открывает мастер «Настройка ERP: ваша компания»: название (обязательно), ИНН,
   юридический адрес, телефон, e-mail. Вы становитесь владельцем; `OWN_COMPANY_ID` вписывать не нужно.
6. Остальное — «Настройки → Реквизиты» в ERP (банк, подписант, логотип); затем ключи моделей, бот Telegram, почта в Платформе («Настройки · Подключения · Почта» — один SMTP на CRM, ERP и EDS;
   до настройки любое письмо сразу получает итог «Почта не настроена», в очереди не ждёт).

Мастер показывается, только пока в ERP нет своей компании, и только администратору. Сотрудник без компании до завершения мастера
видит «администратор ещё не завершил первоначальную настройку ERP».

## 7. Сброс прода и первый запуск (S0-8)

**Когда применять.** Один раз, по решению владельца 2026-10-23: в проде нет ни данных, ни аккаунтов, и он переводится на чистые базы
(стратегия §7, волна 10). Сценарий **разрушает** базы `crm` и `erp`, файлы приложений в RustFS и тома Redis. На живых данных его не
запускают; после первого запуска он не нужен.

**Что делает** `infra/deploy/reset-prod.sh [тег]` (VPS 1, под `deploy`; тег по умолчанию — `state/current_tag`; ввод идёт с терминала,
флага «без вопросов» нет — нужен `ssh -t`):

| Шаг | Действие | Не трогает |
|---|---|---|
| 0 | Проверки до разрушения: `.env.prod`, релиз, **подтверждение вводом имени домена CRM**, ключи S3 на сервис (`make-env-prod.sh s3-keys`: недостающие дописывает и генерирует, значения не печатает; если ключи `wal`/`backup` созданы заново — в конце напоминание про VPS 2), `compose pull`, `cpu-baseline-check.sh` | — |
| 1 | Останавливает приложения проекта (CRM, ERP, Cabinet, Платформа, Redis, Langfuse, воркеры) | `rustfs`, `caddy`, `litellm`, `clickhouse` продолжают работать |
| 2 | **Дамп** `crm` и `erp` (`predeploy-dump.sh`) и копия в `/opt/rt/state/reset/dumps/<время>/` (там дамп не вытесняется ротацией) | — |
| 3 | Пересоздаёт `crm` и `erp` на VPS 2: `DROP DATABASE … WITH (FORCE)`, затем `10-prod-init.sh` (`CREATE DATABASE` с владельцем-ролью, `pgvector` в `crm`). С VPS 1 проверяет, что обе базы пусты | базы `litellm` (ключи моделей) и `langfuse`; роли и пароли |
| 4 | Очищает бакеты RustFS `erp-private`, `erp-public`, `erp-temp`, `client-documents`, `tg-attachments`, `kb-sources` корневым ключом (одноразовый `s3-init`: ключи сервисов чужих бакетов не видят, S0-9) | бакеты `backups`, `wal`, `langfuse` |
| 5 | Удаляет тома Redis: `redis_data` (старый), `redis_broker_data`, `redis_cache_data` | `s3_data` (RustFS), `caddy_data` (**сертификаты**), `caddy_config`, `postgres_*` |
| 6 | `deploy.sh <тег>`: миграции на пустые базы, `up`, smoke | — |
| 7 | Печатает, где взять код первого запуска CRM (сам код не печатает) | — |

**Решения, принятые в сценарии.**

- **Шаг 3 — отдельным заходом на VPS 2.** У `deploy` на VPS 2 нет `sudo`, а давать VPS 1 ключ `root` от VPS 2 ради одного сброса не нужно. Скрипт
  печатает команду для VPS 2 (`<каталог>/infra/deploy/reset-prod.sh db --drop crm,erp`, от root), ждёт Enter и сам проверяет с VPS 1, что базы пусты и
  `vector` в `crm` на месте. Если у VPS 1 есть ключ к VPS 2, `RT_RESET_DB_SSH=root@<VPS 2>` делает этот заход сам. Режим `db` принимает только `crm` и `erp`
  (`litellm` и `langfuse` он отклоняет) и сверяет число таблиц `litellm` до и после. **Барьер перед `DROP`:** либо VPS-1-часть передаёт флаг `--dump-taken <каталог дампа>` (только
  после снятия дампа; так работает `RT_RESET_DB_SSH`), либо человек вводит `crm,erp` с терминала; без флага и без терминала режим отказывает. На VPS 2 каталог `infra` должен быть той же версии, что релиз
  (при выкладке S0-3 его обновляют так же, как в п. 1.3: скопировать `infra/` релиза в `/opt/rt-db/infra`).
- **WAL-архив не переключается.** Кластер PostgreSQL тот же: `DROP`/`CREATE DATABASE` — обычные транзакции в том же потоке WAL, имена сегментов не повторяются,
  поэтому `WAL_S3_PREFIX` и `WAL_ENC_KEY` остаются прежними (смена префикса — только при новом кластере, `initdb`, и по `backup-pitr.md` §6). Следствие: на момент до
  сброса (до 14 суток) восстановление на момент времени остаётся возможным и вернёт старые данные; бакет `wal` сценарий не чистит. Чтобы у новых баз была своя
  базовая копия раньше ночной, после первого запуска можно выполнить на VPS 2 `docker exec -u postgres rt-db-walg-1 walg-daemon --backup-now`.
- **`langfuse` не сбрасывается.** Это служебная база трассировки (аккаунтов и данных клиентов в ней нет), её ключи прописаны в env CRM, а ClickHouse/Langfuse на этих
  VPS не запускаются (`servers.md`, «CPU прод-VPS»): сброс ничего не очистил бы и только создал бы расхождение ключей.
- **Дампы `backups` на VPS 2** (`/var/backups/rt`, бакет `backups`) хранят прежние данные до конца срока хранения (14 дней). Если они не должны жить дольше, владелец
  решает отдельно: сценарий их не удаляет.
- **Повторный запуск безопасен.** Шаги 1, 3–5 идемпотентны (остановленное не останавливается, пустые базы пропускаются, пустые бакеты и отсутствующие тома — не ошибка), дамп
  второй раз не снимается. Состояние прерванного сброса — `/opt/rt/state/reset/run` (дамп снят, данные сброшены); если «данные сброшены» уже записано, повтор в течение
  24 ч пропускает шаги 1–5 и сразу деплоит. Начать заново: `rm /opt/rt/state/reset/run`.

### 7.1. До сброса

1. **Сохранить офлайн** (если ещё нет): `/opt/rt/.env.prod`, `/opt/rt-db/.env.db`, отдельно `BACKUP_ENC_PASSPHRASE`, `WAL_ENC_KEY`, `LITELLM_SALT_KEY`; токен бота Telegram от BotFather
   (он хранится в базе CRM и исчезнет вместе с ней; после сброса вводится в «Подключениях» заново); при желании — пароли и ключи моделей, которые лежат у владельца вне сервера.
   Ключи моделей в базе `litellm` сохраняются, но ключ `LITELLM_SALT_KEY` обязателен для их расшифровки.
2. **Переменные VPS 1** (порядок важен, подробности — `backup-pitr.md` §1): `infra/deploy/make-env-prod.sh init` допишет новые переменные (`REDIS_BROKER_PASSWORD`,
   `REDIS_CACHE_PASSWORD`, `WAL_*` и др.), **впервые сгенерирует `WAL_ENC_KEY`** и ключи S3 на сервис `S3_*` (прежний `S3_ACCESS_KEY/S3_SECRET_KEY` станет корневым `S3_ROOT_*`;
   S0-9). Сразу после `init`: (а) **сохранить `WAL_ENC_KEY` офлайн** — повторный `init` после `drop-db-only` создаст другой ключ, а потерянный не восстановить; (б) вписать вместо
   заглушек `192.0.2.x` реальные адреса: `WAL_S3_ENDPOINT=http://<APP_INTERNAL_IP>:9000` (и `BACKUP_RUSTFS_ENDPOINT`, если `init` его дописал; деплой отказывается работать с
   заглушками). `drop-db-only` пока **не** запускать: сначала п. 4. `PLATFORM_DOMAIN` и A-запись на месте (раздел «Платформа»).
3. **Деплой main** обычным способом (Actions → Deploy, `ref` = `main`): он создаёт бакет `wal` и ключи сервисов (`s3-init`), без них архив на VPS 2 только копит WAL на диске. Если деплой
   упал на миграциях старых данных — это не помеха сбросу: релиз уже лежит в `/opt/rt/releases/<sha>/`, а сам сброс (шаг 6) поднимет стек и создаст бакеты. Нужно только,
   чтобы там был `infra/deploy/reset-prod.sh` (`ls`), а образы с этим тегом уже в GHCR.
4. **VPS 2** (S0-3, ключи S3 — S0-9): дописать в `/opt/rt-db/.env.db` **только** настройки WAL и ключи S3 — слепой `extract-db > .env.db` перезаписал бы пароли баз VPS 2.
   Ключи берутся из `extract-s3` (ключи сервисов `wal` и `backup`, не корневой), остальное `WAL_*` — из `extract-db`; прежние строки этих переменных на VPS 2 заменяются:
   ```bash
   # VPS 1, от deploy (файл с секретами — только для владельца)
   umask 077
   { infra/deploy/make-env-prod.sh extract-db | grep -E '^(WAL_|BACKUP_RUSTFS_(ENDPOINT|BUCKET)=)' | grep -vE '^WAL_S3_(ACCESS|SECRET)_KEY='; infra/deploy/make-env-prod.sh extract-s3; } > /tmp/vps2.env
   scp /tmp/vps2.env deploy@<VPS 2>:/tmp/vps2.env && shred -u /tmp/vps2.env
   # VPS 2, от deploy: убрать прежние строки этих переменных, дописать новые, пароли баз не трогать
   ssh deploy@<VPS 2> 'f=/opt/rt-db/.env.db; t=$(mktemp); grep -vE "^($(cut -d= -f1 /tmp/vps2.env | paste -sd"|" -))=" "$f" > "$t"; cat /tmp/vps2.env >> "$t"; cat "$t" > "$f"; shred -u "$t" /tmp/vps2.env; chmod 600 "$f"'
   # затем обновить /opt/rt-db/infra версией релиза (п. 1.3) и поднять базу с WAL-архивом
   ssh root@<VPS 2> /opt/rt-db/infra/deploy/db-up.sh
   # после этого на VPS 1:
   infra/deploy/make-env-prod.sh drop-db-only
   ```
   Проверка WAL — `backup-pitr.md` §1 («Проверка»): `postgres` и `walg` healthy, бакет `wal` непустой.
5. Не запускать сброс, пока в `main` вливается PR (гонка с релизом, раздел 6).

### 7.2. Сброс и первый запуск

```bash
# VPS 1, под deploy, интерактивно (ssh -t): подтверждение — имя домена CRM; тег указывайте явно; на шаге 3 скрипт попросит выполнить команду на VPS 2
ssh -t deploy@<VPS 1> /opt/rt/releases/<sha>/infra/deploy/reset-prod.sh <sha>
# VPS 2, по просьбе скрипта на шаге 3, от root, с терминалом (-t): режим db попросит ввести crm,erp
ssh -t root@<VPS 2> /opt/rt-db/infra/deploy/reset-prod.sh db --drop crm,erp     # затем Enter в сеансе VPS 1
```

После сообщения «сброс завершён» — первый запуск (один заход на сервер — за кодом, дальше браузер):

1. Код первого запуска CRM (живёт 24 ч, выпускается при каждом старте `crm-api`, пока нет администратора): `ssh deploy@<VPS 1> 'docker logs rt-platform-crm-api-1 2>&1 | grep setup_code_issued | tail -1'`.
   Нужна **последняя** строка: журнал контейнера хранит и прежние запуски (скрипт в конце печатает имя контейнера и число найденных строк).
2. `https://<CRM_DOMAIN>/setup` → код, e-mail и пароль первого администратора (пароль задаёт владелец).
3. **Платформа: Admin → Подключения** (то же есть в консоли CRM): бот Telegram — токен от BotFather; ERP — кнопка «Подключить ERP»: адрес `http://erp-backend:8000`
   подставлен, **код не нужен**, вводится пароль администратора (`crm-erp-pairing.md`). Окно «без кода» одноразовое: на чистых базах оно открыто.
4. Роли: «Пользователи» — доступ в ERP (`platform_access`) и роли сотрудников; мастер ERP «Настройка ERP: ваша компания» — при первом входе в ERP (раздел «Первый вход», п. 5–6).

### 7.3. Что проверить после

| Что | Как | Ожидается |
|---|---|---|
| Все домены | `curl -sS -o /dev/null -w '%{http_code}\n' https://<CRM_DOMAIN>/health` (то же для ERP и Cabinet) и `https://<PLATFORM_DOMAIN>/api/v1/health` | 200; у Платформы `"status":"ok"` |
| `/mcp` снаружи | `curl … https://<домен>/mcp/x` для CRM, ERP, Cabinet, Платформы; `https://<ERP_DOMAIN>/mcp/erp/` | 404 везде |
| Машинный API и admin ERP | `curl … https://<ERP_DOMAIN>/api/integration/v1/health` и `…/admin/` | 404 |
| Сервисы VPS 1 | `docker compose -f /opt/rt/current/infra/compose/base.yml -f /opt/rt/current/infra/compose/prod.yml --env-file /opt/rt/.env.prod ps` | `crm-bot`, `crm-api`, `erp-backend`, `litellm`, `redis-broker`, `redis-cache`, `platform-bff` — `healthy`; `redis` (старый) и `redis_data` нет |
| `walg` и `postgres` на VPS 2 | `docker inspect --format '{{.State.Health.Status}}' rt-db-walg-1 rt-db-postgres-1` | `healthy`; `docker exec -u postgres rt-db-walg-1 rt-pitr status` — архив идёт |
| Что сохранилось | в «Подключениях» CRM модели и ключи на месте (база `litellm`); `ls` бакетов `backups` и `wal` не пуст; сертификаты Caddy те же (сайт открывается без паузы на выпуск) | да |
| Что очищено | `/setup` открыт (мастер), список лидов/клиентов пуст, бакеты `erp-*` пусты | да |
| Бот | сообщение боту после ввода токена; `docker compose … logs crm-bot` | отвечает, без `409` дольше минуты |

### 7.4. Если сброс упал на середине

Состояние всегда видно в выводе скрипта (номер шага) и в `/opt/rt/state/reset/run`. Общее правило: **повторите тот же запуск** (`reset-prod.sh <sha>`, ввод домена снова) —
выполненное не повторяется. Блокировка от двойного запуска — `/opt/rt/state/reset.lock` (после жёсткого обрыва: `rmdir`).

| Где упало | Что с данными | Что делать |
|---|---|---|
| До шага 1 (`pull`, `cpu-baseline-check`, `config`, неверный домен) | не тронуто, приложения работают | исправить причину (образ в GHCR, `.env.prod`), запустить снова |
| Шаг 1–2 (остановка, дамп) | приложения остановлены, базы и файлы целы | дамп не прошёл — доступ VPS 1 → VPS 2:5432 (раздел 5, `pg_dump-гейт`); поднять приложения можно `deploy.sh <прежний тег>`; затем повторить сброс |
| Шаг 3 (база) | дамп есть; базы могли удалиться не обе | повторить команду на VPS 2 (`DROP IF EXISTS` и init идемпотентны); `docker logs rt-db-postgres-1`; затем снова `reset-prod.sh` |
| Шаг 4–5 (бакеты, тома) | базы уже пусты, приложения остановлены | причина — RustFS не healthy / образ CRM не запускается (`docker compose … logs rustfs`); повторить запуск |
| Шаг 6 (миграции, `up`, smoke) | данные сброшены, дамп сохранён | чинить причину по разделу 5 (`logs erp-backend crm-api`, DNS, сертификат); затем `reset-prod.sh <sha>` (пропустит шаги 1–5) или `deploy.sh <sha>` |

**Откат данных** (нужен только если сброс сделан по ошибке): приложения остановить, затем восстановление боевой базы из раздела 4, взяв дамп из
`/opt/rt/state/reset/dumps/<время>/{crm,erp}.dump` (на VPS 2 они доставляются как в пункте 4 «Восстановление боевой базы»). Файлы бакетов и Redis восстановить нельзя —
они удалены; поэтому подтверждение вводом домена обязательно.

### 7.5. Архитектору: последовательность команд

1. Перед началом (владелец/архитектор): офлайн-копии `.env.prod`, `.env.db`, `BACKUP_ENC_PASSPHRASE`, `WAL_ENC_KEY`, `LITELLM_SALT_KEY`, токен бота (п. 7.1.1). Убедиться, что в `main` ничего не вливается.
2. VPS 1: `infra/deploy/make-env-prod.sh init` (WAL_ENC_KEY и ключи S3 на сервис генерируются; прежний `S3_ACCESS_KEY` становится корневым) → сразу сохранить `WAL_ENC_KEY` офлайн → вписать `WAL_S3_ENDPOINT=http://<APP_INTERNAL_IP>:9000` (и `BACKUP_RUSTFS_ENDPOINT`, если там заглушка). `drop-db-only` пока не запускать (п. 7.1.2).
3. Actions → Deploy → `ref` = `main`, `action` = `deploy` (создаёт бакет `wal` и ключи сервисов). Дождаться окончания; красный результат на миграциях старых данных допустим, если релиз `<sha>` лёг на VPS 1.
4. VPS 2 (п. 7.1.4): `extract-db | grep -E '^(WAL_|BACKUP_RUSTFS_(ENDPOINT|BUCKET)=)'` без `WAL_S3_*_KEY` + `extract-s3` → заменить такие же строки в `/opt/rt-db/.env.db` (не перезаписывать файл, пароли баз не трогать) → обновить `/opt/rt-db/infra` → `ssh root@<VPS 2> /opt/rt-db/infra/deploy/db-up.sh` → на VPS 1 `drop-db-only`.
5. `ssh -t deploy@<VPS 1> /opt/rt/releases/<sha>/infra/deploy/reset-prod.sh <sha>` → ввод имени домена CRM (на шаге 0 скрипт сам вызовет `s3-keys`) → на шаге 3 в другом окне `ssh -t root@<VPS 2> /opt/rt-db/infra/deploy/reset-prod.sh db --drop crm,erp` (ввод `crm,erp`) → Enter в сеансе VPS 1.
6. Код: `ssh deploy@<VPS 1> 'docker logs rt-platform-crm-api-1 2>&1 | grep setup_code_issued | tail -1'` → `https://<CRM_DOMAIN>/setup` → Платформа: Admin → Подключения (бот, «Подключить ERP») → роли → проверки п. 7.3.
7. Данные для входа передать владельцу; затем гейт этапа 0 (`wave10-stage0.md` §3).
