# CONTRACTS — контракты доменов: CRM, ERP, EDS, портал Cabinet, BFF Платформы и шина `rt_bus`
Статус: действует · Владелец: архитектор · Обновлено: 2026-10-29

Начат 2026-10-13 · Версии файлов — `info.version` в `packages/contracts/openapi/*.yaml`; номер версии в тексте ниже
означает «с какой версии», а не текущую · Источник истины — файлы в `packages/contracts/` (OpenAPI — в том числе `crm.yaml`, который генерирует CRM, — и JSON-схемы);
этот документ объясняет их. Изменение контракта — PR с обеих сторон в одной вехе (ORCHESTRATOR §3.3).

## 0. Общие правила

- Транспорт: HTTPS, JSON, UTF-8. Даты — ISO-8601 с часовым поясом. Деньги — строка с двумя знаками и
  код валюты ISO-4217. Идентификаторы — целые, непрозрачные для другой стороны.
- Ошибки — `{"detail": "<CODE>"}` (формат ERP) и `{"error": {"code": ..., "reason": ...}}` (формат CRM,
  ADR-0017); каждая сторона сохраняет свой формат, клиенты генерируются из OpenAPI.
- Идемпотентность: заголовок `Idempotency-Key` на всех POST; ERP хранит ключ 7 дней.
- Аутентификация машин: `Authorization: Bearer <SERVICE_TOKEN>` (по токену на направление:
  `CRM→ERP`, `ERP→CRM`), ротация без простоя (два активных). Токены выдаёт **сопряжение по одноразовому коду**
  (§2, «Сопряжение»): CRM генерирует их сама, ERP хранит шифрованно в базе; секреты окружения (`.env`) — запасной путь,
  пока сопряжения нет.
- Внешние идентификаторы хранят обе стороны: CRM — `erp_company_id`, `erp_deal_id`, `erp_document_id`;
  ERP — `crm_client_id`, `crm_lead_id`, `crm_contact_id`, `crm_user_id`.
- Никакие вызовы не принимают идентификатор клиента от модели: для агентов — только `X-Agent-Context`.

## 1. Пространства API ERP

| Пространство | Префикс | Кто зовёт | Аутентификация |
|---|---|---|---|
| internal | `/api/v1/` | BFF Платформы (до 1.0 — контракт Платформы, DECISIONS 2026-10-29) | JWT сотрудника |
| portal | `/api/portal/v1/` | Cabinet SPA (клиенты) | сессия портала (Telegram initData / magic-link) |
| integration | `/api/integration/v1/` | CRM | сервисный токен |
| mcp | `/mcp/erp` | агент CRM | `X-Agent-Context` (HMAC) |

Contract-first действует для `portal`, `integration`, событий и `erp-mcp`: их файлы в `packages/contracts` пишутся руками и сверяются с кодом сторожами ERP. **`internal` — наоборот: `openapi/erp-internal.yaml` генерируется из drf-spectacular (срез `/api/v1/` выгрузки `apps/erp/backend/schema.json`; `make -C apps/erp openapi`) и руками не правится.** Дрейф кода и выгрузки ловит `make -C apps/erp openapi-check` (`make ci-local erp`, шаг CI «ERP · check»). Правдивость описания (D2-0, B-011): выгрузка `/api/v1/` строится без предупреждений drf-spectacular (`manage.py openapi_v1_check`, тоже в `openapi-check`), тела отказов описаны общими компонентами `ErrorDetail`/`BadRequest`, а живые ответы операций, которые зовёт BFF, сверяет с выгрузкой `core/tests/test_openapi_*_conformance.py` в тестах ERP. Типы ERP SPA строятся из `backend/schema.json`, отдельного `generated/erp-internal.d.ts` нет.

## 2. Integration API (CRM → ERP)

| Метод и путь | Назначение | Тело / ответ (главное) |
|---|---|---|
| `POST /clients/handoff` | передача клиента из CRM | вход: `crm_client_id`, `crm_lead_id?`, `company{name, inn?, segment?, language}`, `contacts[{crm_contact_id, name, phone?, email?, telegram_user_id?, language, is_primary, preferred_channel}]`, `need{summary, product_interest[], attachments[]?}`, `owner{crm_user_id, name}`, `consent{given_at, version}`, `create_request: bool`, `invite{channels: [telegram, email]}`. Ответ: `erp_company_id`, `erp_request_id?`, `invite{sent_via[], cabinet_url, error?, email_request_key?}`. Идемпотентно по `crm_client_id` |
| `POST /clients/{crm_client_id}/invite` | повторное приглашение контакта другим каналом (0.8.0, D1-9) | вход: `channel: email|telegram|both`, `crm_contact_id?` (без него — основной контакт). Ответ всегда 200: `sent_via[]`, `cabinet_url`, `email_request_key?` — ключ письма-приглашения в почте CRM (B-MAIL-1: по нему CRM показывает менеджеру итог письма из своего журнала почты), `error?` — код причины, если не ушло ни одним каналом (`CONTACT_EMAIL_REQUIRED`, `CONTACT_TELEGRAM_REQUIRED`, `EMAIL_DELIVERY_FAILED`, `CONTACT_CHANNEL_REQUIRED`, `INVALID_CHANNEL`, `COMPANY_ARCHIVED`, `COMPANY_NOT_CLIENT`, `CONTACT_ARCHIVED`, `CONTACT_WITHOUT_COMPANY`, `CONTACT_NOT_FOUND`); 404 — клиент неизвестен |
| `POST /clients/{crm_client_id}/requests` | «Создать заявку» CRM для переданного клиента (шов 0.9.0, CRM-03, W16-D1-2) | вход: `crm_request_id` (строка `deals` CRM — ключ идемпотентности), `crm_lead_id?`, `contact?` (как в передаче; незнакомый ERP контакт создаётся и сопоставляется; e-mail не обязателен), `need{summary, product_interest[]?}`, `owner{crm_user_id, name}` (менеджер заявки — владелец сделки ERP, B-008), `urgency: normal\|urgent`, `letter_file_id?` (файл письма в EDS), `process: v3`. Ответ: `erp_company_id`, `erp_request_id`, `number` (`ЗВ-ГГГГ-NNN`). Клиент не передан — 404 `CLIENT_NOT_FOUND`; повтор `crm_request_id` — 200 с той же заявкой; тот же `Idempotency-Key` с другим телом — 409 `IDEMPOTENCY_CONFLICT` (ничего не создано; CRM: заявка `failed`, `erp_request_conflict`, без повтора) |
| `PUT /contacts/{crm_contact_id}` | обновление контакта / Telegram-привязки | те же поля контакта |
| `GET /companies/{erp_company_id}/contacts` | сверка копии контактов CRM с людьми ERP (PTY-16) и значения человека для карточки клиента: `GET /clients/{id}/contacts` CRM у переданного клиента отдаёт имя, должность, e-mail и телефон из ERP (ждёт 3 с, дальше — копия CRM), только чтение | связи компании: `erp_contact_id`, `erp_person_id`, `crm_contact_id`, имя, e-mail, телефон, должность, архив, `updated_at` |
| `PUT /companies/{erp_company_id}/contacts/{crm_contact_id}` | правка контакта сотрудником из CRM (PTY-16) | только изменённые поля; снимок `contact.*` пустое в ERP дополняет, разные непустые значения не переписывает |
| `GET /companies/{erp_company_id}/summary` | карточка клиента для CRM | открытые сделки, последний документ, дебиторка, ближайшая поставка |
| `GET /companies/{erp_company_id}/deals` | список сделок | `[{erp_deal_id, number, title, stage, amount, currency, next_step, updated_at}]`; `amount` — сумма последнего КП, отправленного клиенту, `null` — КП ещё не отправлялось (черновик не утекает) |
| `GET /deals/{erp_deal_id}` | сделка | стадия, КП (версия, статус, публичная ссылка), договор, счета, поставки (проекция клиента), акты |
| `GET /deals/{erp_deal_id}/documents` | документы сделки | `[{erp_document_id, kind, number, date, title, status}]` |
| `GET /documents/{erp_document_id}/link` | ссылка на файл | подписанный URL на 10 минут на публичный маршрут ERP (токен проверяется во вьюхе); выдача и скачивание — в журнал ERP с `crm_*` контекстом; без сопоставления компании, черновик или внутренний документ — 404 |
| `GET /catalog/search?q=&mode=lead|client` | опубликованный каталог | в режиме `lead` без цен и остатков; в `client` — с ценой и статусом наличия |
| `POST /users/provision` | сотрудник из CRM | `crm_user_id, email, name, role (admin|backoffice), permissions[]` (коды каталога ERP, `ErpPermission`; чужой код → 422), необязательное `role_codes[]` (системные роли бэк-офиса, `SystemRoleCode`: `CALCULATION, CATALOG_SUPPLY, FULFILLMENT, FINANCE, HEAD, VIEWER`; чужой код → 422; поля нет — системные роли не трогаются; ERP снимает только выданные ранее из CRM; ручные роли не затираются); ответ `erp_user_id`; e-mail занят другим пользователем ERP (другой `crm_user_id` или нет сопоставления) → 409 `EMAIL_CONFLICT` |
| `DELETE /users/{crm_user_id}/sessions` | отзыв сессий и входа | при снятии доступа в CRM: refresh и access-токены гаснут (прежний access → 401), вход закрыт; аудит `sso.revoke` |
| `GET /health` | здоровье для «Состояния системы» CRM и центра внешних сервисов | версия, миграции применены, очередь жива; `externals[]` (M3-ERP-06, необязательно) — внешние сервисы ERP: `code` (`cbu_rates`, `customs_tariff`, `cbu_banks`, `mail`, `litellm`, `s3`, `sentry`), `status` (`ok`/`degraded`/`fail`/`unknown`/`disabled`), `enabled`, `switchable`, `last_success_at`, `last_error_at`, `last_error` (≤ 200 знаков, без секретов), `ok_24h`, `errors_24h` |
| `PUT /externals/{code}/switch` | выключатель внешнего сервиса ERP из центра внешних сервисов CRM (M3-ERP-06) | вход: `enabled`, `reason?`; ответ: `code`, `enabled`, `changed_at`. Идемпотентно; неизвестный `code` → 404, Sentry (`switchable: false`) → 409 `NOT_SWITCHABLE` |
| `POST /pairing/accept` | сопряжение по одноразовому коду (вместо ручного копирования ключей) | вход: `crm_to_erp_token`, `erp_to_crm_token`, `webhook_secret` (CRM генерирует сама); аутентификация — код сопряжения, не сервисный токен. Ответ: `paired`, `paired_at`, `erp_version`. Вместо кода допустим `X-Pairing-Proof` (bootstrap, ниже). Ошибки 401: `PAIRING_CODE_INVALID`/`_EXPIRED`/`_USED`, `PAIRING_PROOF_INVALID`/`_EXPIRED`/`_REPLAYED`; 409 `BOOTSTRAP_CLOSED` |
| `POST /pairing/rotate` | ротация ключей без простоя | вход — новая тройка секретов под действующим токеном CRM→ERP; прежний токен действует ещё `previous_token_valid_until` (два активных), затем 401 |

Сопряжение (M3-ERP-05, M3-CRM-10, §3.13 ORCHESTRATOR): ERP выпускает код (суперпользователь в «Настройки → Интеграция с CRM»
либо `manage.py pairing_code`; 15 минут, один раз, хеш в базе, новый код гасит прежний). Админ в CRM «Подключения → ERP» вводит адрес и
код, CRM генерирует три секрета (токены CRM→ERP и ERP→CRM, секрет вебхуков), вызывает `POST /pairing/accept` с кодом вместо токена,
сохраняет секреты у себя и сразу делает «Проверить связь» (`GET /health`). ERP хранит секреты шифрованно в базе
(Fernet, ключ из `SECRET_KEY`); аутентификация integration берёт токены оттуда, а от секрета вебхуков шина выводит секреты пары CRM ↔ ERP (§9.3); `.env` — только
пока в базе пусто. «Обновить ключи» — `POST /pairing/rotate`: ERP принимает новую тройку по действующему токену, прежний токен CRM→ERP действует
ещё переходный срок (по умолчанию 1 час), прежний секрет вебхуков (а с ним и выведенный из него секрет пары) CRM принимает наравне с новым. Читатель терпимый: новые поля
ответов сопряжения CRM игнорирует.

**Первое сопряжение без кода (bootstrap).** На свежем проде в ERP некому выпустить код, а сотрудники приходят из CRM
провижинингом, который требует сопряжения. Поэтому пока окно открыто, CRM вместо кода присылает `X-Pairing-Proof:
v1.<ts>.<jti>.<hex>` — доказательство владения общим `PLATFORM_SSO_SECRET` (модель доверия: «владение общим секретом платформы =
право первого сопряжения»). Ключ = `HKDF-SHA256(PLATFORM_SSO_SECRET, info="rt-pairing-v1")`, подпись =
`HMAC-SHA256(ключ, "<ts>.<jti>.<sha256-hex тела>")`; окно метки 300 с, `jti` одноразов (10 минут), тело привязано хешем. Окно
закрывается НАВСЕГДА после первого успешного сопряжения любым способом (постоянный флаг ERP): дальше 409 `BOOTSTRAP_CLOSED`, только код
из ERP или «Обновить ключи». Тест-вектор — `packages/contracts/examples/pairing-bootstrap.json`.


`externals[]` в `/health` (M3-ERP-06) строится по журналам и счётчикам ERP без обращений к самим сервисам — ответ быстрый
(< 300 мс). Добавлено аддитивно (необязательное поле, новая операция); читатель CRM терпимый: нет поля — «нет данных»,
неизвестные `code` и `status` пропускаются. Выключенный из CRM сервис ERP не вызывается (курсы и ТН ВЭД — прогон
пропускается, почта — `FAILED` «выключено из CRM», модели — нейтральный отказ, S3 — запись отклоняется).

«Создать заявку» (W16-D1-2): CRM коммитит лида-клиента и заявку (`deals` с сутью, срочностью, контактом и id файла письма EDS),
задача после коммита передаёт клиента, если его ещё нет в ERP (`/clients/handoff` с `create_request: false`), затем вызывает
`POST /clients/{crm_client_id}/requests`. Номер заявки `Deal.number` (`ЗВ-ГГГГ-NNN`, после принятия КП — `ПР-ГГГГ-NNN` с тем же
NNN; ERP-09) выдаёт ERP из счётчика года под блокировкой, без пропусков; он же — `number` в `DealListItem`, `DealRef` событий
и инструментах `erp-mcp`. Список сделок ERP (`GET /api/v1/crm/deals/?search=`) ищет по номеру под любым префиксом, названию и
компании. Портал (Cabinet) показывает тот же номер и стадию `DealRef.stage` (`request` | `project`, `erp-portal.yaml` 0.14.0):
подпись «Заявка» / «Проект» берётся из стадии, а не из префикса номера.

Передача (`/clients/handoff`): компания ищется по `crm_client_id`, затем по ИНН; сопоставление создаётся **до** сделки, поэтому
`request.created(source=crm)` и `invite.sent` доходят до CRM; ИНН чужого `crm_client_id` — 409 `INN_CONFLICT`; компания партнёра кабинета, найденная по ИНН, — 409 `PARTNER_VERIFICATION_REQUIRED` (сопоставление не создаётся, PART-CRM); согласие хранится
в ERP как пришло. Стадия `stage` во всех ответах, событиях и инструментах MCP — одна функция сопоставления FSM ERP → шкала
контракта (`DealStage`, 11 кодов). Статусы строк поставки: ERP — `assembling…delivered`, клиент — `accepted`/`disputed`.

## 3. События (ERP → CRM)

> **Вебхук ERP → CRM заменён шиной `rt_bus` (волна 11, B3, ADR-0014).** ERP больше не шлёт `POST {CRM}/api/v1/integrations/erp/events`:
> `CRM_WEBHOOK_URL`, подпись событий `ERP_WEBHOOK_SECRET`, журнал `IntegrationWebhookEvent`, ретраи 1 мин … 24 ч, сигналы Django
> и проверка по `events.schema.json` удалены. Те же 22 события публикуются сервисами ERP в транзакции изменения как
> `uz.railtech.erp.<событие>.v1` (§9): тело события (без `version`, `event`, `occurred_at` — они в конверте) стало полем `data`
> конверта CloudEvents, схемы — `packages/contracts/events/erp/*.v1.json`. Доставка, подпись `X-RT-Signature`, окно 300 с,
> повторы, DLQ и «читатель терпимый» — §9.3–§9.4; публикация и приёмник ERP — §9.7. Подпись по `X-Event-Id`/`X-Timestamp`/
> `X-Signature` и ответ CRM «200 + `rejected`» прежней схемы больше не действуют. Файлы `events.schema.json` и
> `examples/events/*.json` удалены (B4: последних потребителей не осталось).

События ERP CRM принимает по шине `rt_bus` (§9): **`POST {CRM}/bus/v1/events`** — приёмник библиотеки (`rt_bus.fastapi.bus_router`).
Подпись пары `erp → crm` и окно 300 с (§9.3), идемпотентность по `id` конверта (повтор — 200 без действий), ответы 2xx/401/400/422
(§9.4), неизвестный тип и версия выше поддерживаемой — 200 и `skipped`. Приёмник работает только во внутренней сети: Caddy
`/bus/*` наружу не публикует. Прежнего вебхука `POST /api/v1/integrations/erp/events` нет (B4): ни маршрута, ни подписи
`X-Signature`/`X-Event-Id`, ни журнала `erp_incoming_events`, ни настройки `ERP_WEBHOOK_SIGN_LEGACY`.

Тип события — `uz.railtech.erp.<событие>.v1`, поле `data` конверта — прежнее тело без `version`, `event`, `occurred_at`
(время события — `time` конверта); схемы — `packages/contracts/events/erp/*.v1.json`, модели в CRM — `rt_contracts.events.erp`
(ручной копии нет). **Читатель терпимый** (L10): неизвестные поля в `data` игнорируются; `data` известного типа с неверным
значением или без обязательного поля — 422. Обработка в CRM — в очереди, в транзакции записи inbox (§9.8); ошибка — повтор
через 30 с, 2 мин, 10 мин, затем `failed` (видно в центре внешних сервисов, строка «События из ERP»). Код акцепта обрабатывается
inline и до БД не доходит (§9.2).

Поле `data`: `{erp_company_id, crm_client_id, deal{erp_deal_id, number, title, stage, amount, currency}, actor{type: system|staff|client, name?}, payload{...}}`;
`deal.amount` — сумма последнего КП, отправленного клиенту, или `null`.

| Событие | payload | Что делает CRM |
|---|---|---|
| `request.created` | `source: crm|cabinet|erp`; с W16-D1-2 необязательные `request_number` (ЗВ), `urgency`, `letter_file_id` (файл письма в EDS), `crm_request_id`, `process` | лента лида; зеркало сделки `open` — заявка CRM по `crm_request_id`, иначе открытая сделка лида; EDS — письмо ВХ со срочностью и файлом |
| `deal.stage_changed` | `from, to, reason?` | лента; `external_stage` |
| `quote.sent` | `version, public_url` (личная ссылка получателя, без получателя — страница КП в Кабинете; ADR-0030), `valid_until`; `channels?` (ERP-11: каналы автоотправки по решению директора) | бот: «КП готово» с кнопками — если `channels` нет или в них есть `telegram` |
| `quote.viewed` / `quote.accepted` / `quote.rejected` | `version, number?, reason?, erp_contact_id?, crm_contact_id?, recorded_by_staff?` | лента; при accepted — уведомление ответственному. `recorded_by_staff {staff_name, channel, counterparty_person, occurred_on}` — решение клиента записал сотрудник по подтверждению клиента (A1 волны 18a; `actor.type = staff`); нет поля — клиент решил онлайн |
| `quote.acceptance_code_requested` | `version, erp_contact_id, crm_contact_id, code, expires_at` | бот присылает код контакту в Telegram; `code` не хранится и не логируется (Q-FIX22-1) |
| `contract.signed` | `by: client|company|both` | лента. ERP публикует `both` (скан) и `company`; `client` — только в старых событиях: согласие клиента в кабинете — `contract.status_changed` (`client_agreed`), DECISIONS 2026-11-22 |
| `invoice.issued` / `invoice.paid` / `invoice.overdue` | `number, amount, due_date, link` | бот: «счёт выставлен»; напоминание — только ERP-письмо, бот дублирует по политике |
| `delivery.status_changed` / `delivery.eta_changed` | `line_summary, status, eta, tracking?` | бот: статус/сдвиг по политике «сообщать о сдвигах» |
| `delivery.line_accepted` / `delivery.line_disputed` | `line_no, title, status, remark?, resolution?, decided_at` (`actor.type=client`; при `disputed` замечание обязательно; `resolution` — только при `accepted`: итог претензии, закрытой сотрудником, а не приёмка клиентом) | лента; при `disputed` — уведомление ответственному (FIX-37) |
| `invoice.cancelled` / `act.cancelled` | счёт — как у `invoice.issued`; акт — `number, reason?` | EDS: строка реестра «Все документы» — «Отменён»; CRM: лента; бот молчит |
| `act.issued` / `act.accepted` / `act.returned` | `number, reason?` | бот: «акт ждёт подтверждения»; `act.issued` публикуется с первой отправкой акта из окна «Отправка» (OUT-C), а не с выпуском, и контактам клиента по нему бот молчит |
| `deal.won` / `deal.lost` | `amount, lost_reason?` | зеркало сделки → `won/lost`; стадия лида не меняется (CRM ADR-0022). `deal.won` — когда проект выполнен (акт принят в Кабинете или скан, счета оплачены; DECISIONS 2026-11-22), `deal.lost` — при закрытии без продажи EDS (NOT-CLIENT-TAIL): `deal.lost` запоминается проекцией `closed_deals`; письмо в ожидании резолюции с закрытой заявкой уходит в `rejected` (регистрация, повторная подача и сверка `reconcile-notices --apply` — то же правило), строка «Наложить резолюцию» снимается |
| `document.created` | `erp_document_id, kind, number` | индекс документов клиента в CRM (без файла) |
| `invite.sent` | `channels[]` | лента |
| `invite.requested` | `channel: telegram, erp_contact_id, crm_contact_id, language?` | бот присылает контакту приглашение с кнопкой «Открыть кабинет» (Mini App; ссылок и токенов нет); итог доставки — в карточке клиента (D1-9, Q-FIX23-1). Inline-обработчик, как у кода акцепта |
| `partner.client_requested` (PART-CRM) | **не по форме этой таблицы** (в `data` нет `crm_client_id`, `deal`, `payload`): `erp_company_id`, `company {name, inn?, registration_number?, country?, address?, website?, language}`, `contacts[] {erp_contact_id, full_name, email, phone?, language}`, `actor`, `invited_by_crm_user_id?` — подробнее §9.2 | партнёра пригласили в кабинет, а компания не сопоставлена клиенту: CRM находит клиента (по `erp_company_id`, ИНН, паре «страна + рег. номер» — найденного по ключу привязывает только менеджер) или создаёт, находит контакты по e-mail или создаёт и отвечает `crm.partner.client_resolved` |
| `contact.telegram_test_requested` (NOTIFY-1) | `erp_contact_id, crm_contact_id, language?` (`actor.type=client`) | «Отправить проверочное сообщение» в Профиле кабинета: бот присылает короткое сообщение на языке контакта на **его** привязанный Telegram (`client_contacts.telegram_identity_id`); прореживание — ERP (раз в минуту на контакт). Inline, итог издателю не возвращается |
| `contact.new_device_notice_requested` | `erp_contact_id, crm_contact_id, language?, place` (`company`, `profile`, `company_sign_ins` или `profile_sign_ins`; `actor.type=system`) | вход с нового устройства: бот присылает администраторам и основному контакту сообщение с разделом кабинета, доступным получателю, где завершить сеанс. Inline-обработчик, сбой сети — 503 и повтор |
| `contact.security_notice_requested` (FX-4) | `erp_contact_id, crm_contact_id, language?, kind` (`actor.type=system`) | уведомление безопасности: бот присылает контакту на **его** привязанный Telegram сообщение на его языке о смене банковских реквизитов компании; реквизитов и причин в событии нет. Inline-обработчик, сбой сети — 503 и повтор |
| `document_link.telegram_requested` (ДК-4) | `erp_contact_id, crm_contact_id, language?, kind (code\|link), document_kind, number?, seller_name?, code?, expires_at?, url?` (`actor.type=client` или `staff`; `deal` нет) | личная ссылка документа (ADR-0030) приходит и в бот, если у получателя привязан Telegram: `kind=code` — только код и срок, без данных документа; `kind=link` — вид, номер, продавец и кнопка. `code` и `url` — секреты (маска в outbox и inbox, значение в кэше). Inline-обработчик; письмо остаётся основным каналом |
| `contact.telegram_unlink_requested` (NOTIFY-1) | `erp_contact_id, crm_contact_id` (`actor.type=client`, без имени) | контакт отключил Telegram в кабинете: поле принадлежит CRM (ADR-0015), поэтому ERP просит — CRM отвязывает Telegram от контакта и клиента (лид, его клиент и стадия не меняются — отключение уведомлений не потеря клиента) и публикует `crm.contact.updated` без `telegram_user_id`; повтор и уже отвязанный контакт — без действий. Свой обработчик в очереди, не лента сделки (ADR-0023 п. 3) |
| `mail.requested` (W18A-P1) | не по форме этой таблицы: `request_key`, `purpose`, `to`, `subject`, `content` (шифртекст), `attachments?`, `ref?`, `notify?` — §9.9 | почтовый сервис CRM отправляет письмо ERP (журнал доставки, повторы); итог — `crm.mail.sent|failed` (§9.9) |

## 4. Portal API (Cabinet → ERP)

| Метод и путь | Назначение |
|---|---|
| `POST /auth/telegram` | `{init_data}` → проверка подписи токеном бота (срок ≤ 5 мин), поиск контакта по `telegram_user_id`; сессия (cookie HttpOnly) |
| `POST /auth/magic-link` | `{email}` → письмо со ссылкой и 6-значным кодом (60 мин, одноразовые, B-MAIL-1; новый запрос гасит прежние); ответ, статус и время не зависят от наличия адреса (FX-3, DECISIONS 2026-11-08): один 200 `{status: ok, sent: true, email}`, поиск контакта и письмо — в задаче Celery |
| `POST /auth/code {email, code}` | вход по коду из письма входа или приглашения (B-MAIL-1): верный код гасит и ссылку того же письма; неверный, устаревший код и неизвестный адрес — 422 `LOGIN_CODE_INVALID`, пятый неверный подряд — 429 `LOGIN_CODE_LOCKED` до нового письма |
| `POST /auth/magic {token}` | обмен токена из ссылки входа на сессию; токен приходит во фрагменте ссылки `/auth/magic#token=…` и не попадает в журналы (FIX-20). `GET /auth/magic/{token}` снят в контракте 0.3.0 (FIX-25), маршрут отвечает 404 |
| `POST /auth/logout`, `GET /me` | сессия и контакт, компания, права (`can_act`) |
| `GET /notifications?before_id=&limit=`, `POST /notifications/read {ids \| all}` | колокольчик кабинета (NOTIFY-2, ADR-0023 п. 2): лента контакта сессии по убыванию `id` — вид, группа, объект (тип, id, номер), действие, ключ текста и параметры (текст на языке контакта рендерит Cabinet), ссылка в кабинете, «прочитано»; строка на контакт, только виды, открытые модулям сессии; «прочитать все»; чужие `id` не отмечаются и не раскрываются; модуль `profile`, `can_act` не нужен. `Me.notifications_unread` — счётчик бейджа. Маршрутизатор внешнего канала и таблица событий — [`systems/erp/notifications.md`](../systems/erp/notifications.md) |
| `GET /requests`, `POST /requests` | мои запросы; новый запрос (строки свободным текстом + вложения) → `request.created(source=cabinet)` |
| `GET /quotes`, `GET /quotes/{id}`, `POST /quotes/{id}/request-code`, `POST /quotes/{id}/accept {code}`, `POST /quotes/{id}/reject {reason}` | КП; код акцепта (6 цифр, 15 мин) ERP шлёт контакту в Telegram или на e-mail по запросу — мастер-кода нет |
| `POST /quotes/{id}/comments {text}` | комментарий клиента к КП, пока оно ждёт решения (до 2000 знаков; решённое или истёкшее — 409); лента — `Quote.comments` (автор `client` или `manager`, время); менеджеру — уведомление и блок в карточке КП Платформы (B-CABFIX-1) |
| `GET /contracts`, `POST /contracts/{id}/sign` | договоры |
| `GET /invoices`, `GET /acts`, `POST /acts/{id}/accept {upload_id?}`, `POST /acts/{id}/return {reason}` | счета и акты; при приёмке можно приложить скан подписанного акта (`Act.scan_document_id`) |
| `POST /invoices/{id}/proofs {upload_id, paid_on?, amount?, comment?}` | «Я оплатил»: платёжное поручение из `/uploads` (PDF или изображение ≤ 10 МБ) к счёту компании; в ERP — та же платёжка, что прикладывает менеджер (источник «кабинет»), счёт встаёт на «Платёжки на подтверждение»; оплаченный или отменённый — 409 `INVOICE_NOT_OPEN`. Платёжки счёта — `Invoice.proofs` (`pending` / `confirmed` / `rejected` с причиной; отклонения в ERP пока нет — B-D24-7) (B-CABFIX-1) |
| `GET /deliveries`, `POST /deliveries/{id}/accept`, `POST /deliveries/{id}/dispute {reason}` | поставки по строкам заказа: проекция клиента (статус, ожидаемая дата, трек) и приёмка клиентом по строкам — `accepted` / `disputed` (BUSINESS §9, шаг 9) |
| `GET /documents`, `GET /documents/{id}/file` | документы (поток, аудит) |
| `GET /catalog`, `GET /catalog/{id}` | опубликованный слой с ценой и наличием (решение владельца: только здесь); карточка — изготовитель, артикул изготовителя, страна происхождения, гарантия, фото (главное первым), в `/catalog/{id}` — ещё действующие документы «видно клиенту» (CAT-CARD-2) |
| `GET /catalog/{id}/documents/{doc_id}/file` | файл документа карточки (поток, аудит); скрытый, просроченный, чужой — 404 |
| `GET /company`, `PUT /company`, `GET /team`, `POST /team/invite` | профиль и команда клиента; смена `bank_details` только администратором и только после подтверждения сотрудником (FX-4): `PUT` создаёт запрос, в ответе прежние реквизиты и `bank_change_request`, запрос на проверке — 409 `BANK_CHANGE_ALREADY_PENDING` |
| `GET /home` | Главная кабинета «Что от вас нужно» (CAB-HOME-1): `actions` (по сроку, без срока в конце), `in_progress` (шаг и ближайшая дата), `contact` (ответственный). Срок, сумма и количество — `null`, если данных нет. Разделы — по модулям сессии, только своя компания; счёт — только переданный клиенту (`sent_to_client_at`); контакт без права «действовать» получает пустые `actions` (`can_act: false`). Любая сессия, модуль не нужен |
| `GET /me/telegram`, `DELETE /me/telegram`, `POST /me/telegram/test`, `POST /me/telegram-link` | Telegram контакта (NOTIFY-1, ADR-0023 п. 3): проверочное сообщение — 202 и событие `erp.contact.telegram_test_requested` (не чаще раза в минуту, иначе 429 `TOO_MANY_REQUESTS` с `Retry-After`; без Telegram — 409 `TELEGRAM_NOT_LINKED`); статус по проекции CRM (`linked`, `available`, `account` — `@имя` или имя профиля Telegram: какой аккаунт привязан); новая ссылка при привязанном — 409 `TELEGRAM_ALREADY_LINKED` (сначала «Отвязать»); отключение — 202 и событие `erp.contact.telegram_unlink_requested` (поле меняет CRM); одноразовая ссылка `https://t.me/<бот>?start=tg_…` на 15 минут — токен 51 символ (`tg_` + base64url от версии, языка, `crm_contact_id`, срока, nonce и 120 бит HMAC-SHA256 ключом `HMAC(секрет пары erp → crm, "rt-telegram-link/v1")`), одноразовость держит бот CRM (nonce в базе). Право «действовать» не нужно; без сопоставления с CRM — 422 `CONTACT_NOT_IN_CRM`, без бота или сопряжения — 503 `TELEGRAM_LINK_UNAVAILABLE`. Токен в письма не кладётся: письма ведут на Профиль → «Уведомления» |
| `GET /partner/products`, `GET /partner/products/{id}` | «Мои товары» партнёра (модуль `my_products`, 0.5.0, PART-2): свои карточки (источник данных — компания, либо у неё есть цена) со статусом `draft` / `review` / `returned` (+ причина и замечания по полям) / `published`, полнотой, **только своей** ценой (срок, Incoterms, MOQ, «подтверждена», свежесть `fresh` / `expiring` / `stale` / `expired`) и признаком «есть изменение на проверке»; вкладки — `counts`, плашка — `attention`; чужие цены, другие поставщики и наши цены продажи и закупки не отдаются |
| `GET /partner/price-template`, `POST /partner/price-list` (`multipart/form-data`, `dry_run`), `GET /partner/price-list/{task_id}` | шаблон прайса (тот же, что у сотрудника), загрузка (предпросмотр без записи, затем запись; поставщик — компания сессии) и отчёт по строкам: колонка, код проблемы, значение |
| `POST /partner/products/submit {ids}`, `POST /partner/offers/confirm {ids \| all}` | отправка своих черновиков и возвращённых карточек на проверку (ответ построчный; сотрудникам — уведомление) и «подтвердить актуальность» цен без модерации (цена с истёкшим сроком не подтверждается) |
| `GET /messages?after_id=&limit=`, `POST /messages {text, client_message_id, context?}`, `POST /messages/read {last_id}` | чат кабинета (CHAT-1, ADR-0023, 0.6.0): одна лента на компанию, по возрастанию `id`; опрос ленты отмечает присутствие контакта (`last_seen`, не чаще 30 с). Сообщение и `erp.cabinet.message_posted` — одна транзакция, повтор `client_message_id` в пределах компании — прежнее сообщение (200); метка `context {kind: deal\|quote\|invoice\|act, id}` — только документ своей компании, видимый клиенту (номер подставляет ERP), иначе 404; отправка — `can_act`, отметка «прочитано» — нет. `Me.unread` — непрочитанные контактом ответы менеджера. Модуль `messages` — в шаблонах обеих ролей, не выключается. С CHAT-1b ответ ленты несёт `erased_ids` — уже показанные (не новее `after_id`) сообщения, стёртые по запросу автора: Cabinet заменяет их без перезагрузки |

Все ответы отфильтрованы по компании сессии; тест на каждый эндпоинт «чужая компания → 404».

Документы портала (FIX-23): `GET /documents` отдаёт только выпущенные документы клиентских видов (КП начиная с `sent`, договор,
счёт, акт, накладная, скан подписанного акта; черновики, КП до отправки и внутренние — никогда; видимость КП, договоров, счетов и актов та же, что в их списках); `document_id` / `pdf_document_id` в договорах, счетах,
актах и КП — id из этого списка или `null`; `GET /documents/{id}/file` — PDF потоком с записью аудита, пока не готов — 202 с
`Retry-After` и рендер в очереди. Приглашение коллеги (`POST /team/invite`) доставляется письмом; канал `telegram` — 422
`INVALID_CHANNEL`. Количество строки запроса (`quantity`) — десятичная строка больше нуля или `null`.

Сделка глазами клиента — `deal: {id, number, title}` в запросах, КП, договорах, счетах, актах, строках поставки и
документах (Q-16); `deal_id` рядом — устаревшее поле до перехода Cabinet (FIX-24). Коды `detail` — перечень `ErrorCode`
в контракте (Q-17); новый код добавляется в перечень в том же PR, что и код ERP. Категория каталога — название +
`category_id`, справочник — `GET /catalog/categories` (Q-15, вариант 2 закреплён).

Защита сессии в cookie (FIX-15): каждый `POST` и `PATCH` обязан нести `Idempotency-Key`
(иначе 400 `IDEMPOTENCY_KEY_REQUIRED`) и тело `application/json` (иначе 415 `UNSUPPORTED_MEDIA_TYPE`; исключение —
`multipart/form-data` на `/uploads` и `/partner/price-list`). Cookie — `HttpOnly`, `SameSite=Lax` (веб) или `SameSite=None; Secure` (Telegram
Mini App, настройка `PORTAL_COOKIE_SAMESITE`); CORS разрешает только origin Cabinet. Лимиты частоты — 429
`TOO_MANY_REQUESTS` + `Retry-After`: 120/мин на сессию, 10/мин на IP на вход без сессии, 10/мин на сессию на акцепт КП,
5 в час на e-mail для ссылки входа. Сессия архивной компании или контакта, ушедшего в другую компанию, — 401.

**Документ по ссылке из письма** (ДК-1, ДК-2, [ADR-0030](../adr/0030-cabinet-entry-by-document-link.md), тег `doc-links`):
`POST /doc-links/open|pdf|code|verify|act`. Токен — из адреса `/d/<токен>` Кабинета, в теле запроса (путь токена не несёт).
`open`, `pdf`, `code`, `verify` — без сессии, лимит `portal_doclink` 30/мин и `portal_login` 10/мин на IP; `act` — сессия
контакта той же компании, права проверяются как у остального кабинета (модуль, `can_act`, принятие оферты). Неизвестный токен —
всегда 404 `NOT_FOUND`; отозванная, просроченная и заменённая новой версией ссылка — 410 `DOC_LINK_REVOKED`, `DOC_LINK_EXPIRED`,
`DOC_LINK_SUPERSEDED` без содержимого. Код — 6 цифр, 10 минут, 5 попыток, повтор не раньше 45 секунд (429 `CODE_RESEND_TOO_SOON`),
6 кодов в час на ссылку; уходит только на адрес получателя, записанный при выпуске ссылки. В базе — SHA-256 токена и HMAC кода.
Отзыв — со стороны сотрудников: `POST /api/v1/crm/quotes/{id}/revoke-public-link/` (ERP), в Платформе — `POST /eds/quotes/{id}/revoke-link`.

## 5. `erp-mcp` (для агента CRM)

Контекст — заголовок `X-Agent-Context` по образцу CRM SPEC §7.1: `{crm_client_id, erp_company_id,
mode: prospect|customer, language, iat, exp, jti}` с HMAC ключом из окружения. Типы строгие (целые — только
JSON-integer, не `true`), `iat` и `exp` обязательны, `exp − iat ≤ 60` и `exp ≤ now + 60`, `jti` — UUID v4,
одноразовый (приёмник помнит 10 минут; CRM выпускает новый контекст на каждый вызов инструмента).
Ошибка контекста — 401 `INVALID_AGENT_CONTEXT`, невалидные аргументы — 400 `INVALID_ARGUMENTS`, лимит
частоты по компании — 429. Инструменты не принимают идентификаторов клиента аргументами. Проекция клиента:
КП — только отправленные, принятые, отклонённые; количество поставки, которого ERP не хранит, — `null`;
каталог — только ключи опубликованного слоя. Подробности — `packages/contracts/mcp-tools.json`.

Реализация (FIX-36): `erp-mcp` — отдельный процесс на официальном SDK `mcp` (compose-сервис `erp-mcp`, `http://erp-mcp:8104/mcp/erp`, только внутри сети), а не маршрут Django; состав инструментов и схемы аргументов сервер читает из `packages/contracts/mcp-tools.json` при старте. Ошибка протокола (неизвестный метод) — ответ JSON-RPC с кодом ошибки, не 200 с результатом; ошибка инструмента — результат `isError` с общим кодом (`TOOL_NOT_AVAILABLE_IN_MODE`, `TOOL_EXECUTION_ERROR`, `INTERNAL_ERROR`). Режим `prospect` требует `erp_company_id = null`.

| Инструмент | Режим | Возвращает |
|---|---|---|
| `list_client_deals()` | customer | сделки с стадией и следующим шагом |
| `get_deal_status(erp_deal_id)` | customer | стадия, КП, счета, поставки (проекция), акты |
| `get_delivery_status(erp_deal_id)` | customer | строки: статус, ожидаемая дата, трек |
| `list_client_documents(kind?, date_from?, date_to?)` | customer | документы |
| `get_document_link(erp_document_id)` | customer | подписанный URL (бот отправляет файл) |
| `search_catalog(query, top_k)` | prospect, customer | prospect: название, описание, единица; customer: + цена, наличие, срок |
| `create_request(summary, lines[])` | customer | заявка в ERP от имени клиента (код решает, что это «запрос», модель лишь предлагает текст) |

Клиент CRM (M3-CRM-07, Q-FIX36-1 вариант 1; `apps/crm/backend/app/agents/erp_mcp.py`): контракт не менялся. SDK `mcp` не отдаёт код HTTP-ответа (на 401/400/429 вратаря исключение транспорта одно и то же), поэтому клиент берёт статус и `Retry-After` из `event_hooks` HTTP-клиента. Политика: 401 `INVALID_AGENT_CONTEXT` — контекст выпускается заново (новый `jti`) и вызов повторяется один раз; 429 — ждать `Retry-After` (не дольше 5 с и не больше двух раз), иначе отказ; 400 `INVALID_ARGUMENTS` и сетевой сбой — без повтора. Любой отказ — «ERP недоступен» для хода: бот отвечает «сейчас не могу проверить», не называет чисел и заводит запрос менеджеру. Контекст выпускается только в режиме `customer` (`erp_company_id` — из БД CRM по проверенной привязке Telegram, не от модели); лиду `erp-mcp` не открывается. Модели отданы пять инструментов (`list_client_deals`, `get_deal_status`, `get_delivery_status`, `list_client_documents`, `search_catalog`); `get_document_link` и `create_request` не отданы: файл отправляет код через docs-mcp, запрос оформляет `create_service_request` CRM.

## 6. SSO-токен сотрудника

JWT HS256, секрет `PLATFORM_SSO_SECRET` общий. Выдаёт CRM, обменивает BFF Платформы. Claims: `iss` (`crm`), `aud` (`erp`|`eds`),
`sub` (`crm_user_id`), `email`, `name`, `role`, `permissions[]`, `iat`, `exp` (= iat + 60 с), `jti`.
Приёмник: проверяет подпись, `aud`, срок, одноразовость `jti` (хранит 10 мин), находит пользователя по `sub`
(не создаёт), выдаёт свою сессию, пишет аудит. Доступом к ERP управляет CRM: `users.platform_access`
(`["crm"]` по умолчанию, `["crm","erp"]` — доступ выдан). Выдача токена для ERP (`POST /api/v1/auth/sso/token`,
ответ `{"token"}`, иначе 403) — только при `erp` в `platform_access`. Переходов между старыми SPA и обратного направления
(токен ERP → сессия CRM) нет с 2026-11-11. Выдача доступа → провижининг в ERP, снятие → отзыв сессий
(очередь CRM, ошибки ERP — в центре внешних сервисов). Роль CRM → коды прав ERP: `docs/architecture/sso-token.md`.
Токен для EDS (`aud = eds`, обмен на токен доступа EDS, права — проекция `identity.user.*`) — §10.3 и `sso-token.md`,
«Токен сотрудника для EDS».

## 8. Платформа (SPA → BFF), ADR-0011

Единый интерфейс сотрудников `apps/platform` ходит только в свой BFF; BFF — в CRM и ERP по их API от имени сотрудника.
Контракты Платформы живут рядом с остальными и проверяются `make contracts`:

| Файл | Что | Кто читает |
|---|---|---|
| `openapi/platform-bff.yaml` | API BFF `/api/v1` (0.5.0 — поток подсказок SSE `/events/stream` (B5); 0.3.0 — роли-данные ADR-0012: `RoleRef`, `/admin/roles*` и предпросмотр «что произойдёт», повтор приглашения, передача лидов; 0.2.x — фаза P1: сессия, профиль, очередь, уведомления, поиск, Admin · Оргструктура); добавления — до кода экранов и без подъёма версии, минор — только ломающее (§7.1) | SPA (orval), BFF (тесты ответов по схеме) |
| `platform-rbac.yaml` (+ `.schema.json`) | **каталог возможностей версии 2** (ADR-0012, R-2): разделы с уровнями и отображением в права CRM (casbin) и ERP (`ErpPermission` шва), поля с ограничением, меню, виды работы «Моей очереди», две системные роли и шаблоны; роли — данные в CRM. Единственный каталог ролей в `packages/contracts` (тест в BFF); версия 1 удалена, её снимок — фикстура тестов миграции CRM | CRM (генератор `gen_platform_roles.py`, права и провижининг), BFF и SPA (генератор `apps/platform/scripts/gen_rbac.py`) |
| `platform-capabilities.yaml` (+ `.schema.json`) | **словарь «что может человек»** (ДОСТ-1): ~30 возможностей по шагам сделки с уровнями «смотреть / работать / решать» и действиями словами; каждое действие отображено в существующие условия BFF и коды CRM, ERP, EDS. Только для чтения: выдачу и проверку прав не меняет. v2 (ДОСТ-2, ADR-0033 п. 3) добавляет таблицу записи `write` (уровень строки → разделы и поля матрицы), перечни `couplings`, `lifts`, `sticky`, `outside` и пометку `totals_only`; расчёт — `apps/platform/bff/app/capability_write.py`. Сверка с бэкендами — `packages/contracts/tests/test_platform_capabilities.py`, `apps/crm/backend/tests/unit/domain/test_capabilities_truth.py`, `apps/platform/bff/tests/test_capabilities.py` | BFF (генератор `apps/platform/scripts/gen_capabilities.py`, `/admin/capabilities`, `/admin/users/{id}/capabilities`, `/me/capabilities`), моки SPA (`gen_capability_mocks.py`) |
| `client-statuses.yaml` (+ `.schema.json`) | статусы для клиента SPEC-v3 §2.5 на трёх языках | бот CRM, Cabinet, письма ERP, BFF |
| `client-request-statuses.yaml` (+ `.schema.json`) | слово статуса ЗАЯВКИ (до проекта) в Кабинете на трёх языках и таблица «стадия шины → статус»; одно слово для Кабинета и карточки компании в Платформе (ПРАВДА-2) | Cabinet (i18n), BFF Платформы, тесты ERP |

**Переписка с клиентами отдельно от реестра лидов (B-D18-1, W18A-P3; решение архитектора 2026-10-28).** В каталоге раздел
`crm.leads` даёт CRM `leads:*` — реестр (очередь, список, карточка, воронка) и любой диалог; раздел `chats.external` даёт
`chats:read` (на `full` — ещё `chats:reply`, `chats:note`, `chats:assist`) — только переписку, вложения и заметки команды тех
диалогов, где сотрудник **участвует** (ответственный за лида, клиента или сделку клиента, автор ответа клиенту) или которые
**назначены его зоне**; зона «Счета и оплаты» — право `chats:invoiced` раздела `eds.payments` на полном уровне: диалоги
клиентов, по сделке которых ERP выставила счёт (`deals.invoice_issued_at` CRM из события `erp/invoice.issued`, синхронных
вызовов ERP нет). Зона без `chats:<действие>` переписку не открывает. Правило — детерминированный код CRM
(`app/domain/chat_access.py`); держателю только `chats:*` чужой диалог — 404, без обоих прав — 403. Список открытых диалогов —
CRM `GET /chats`, BFF `GET /chats/external`; лента и вложения — прежние маршруты (`getCrmThread`, `downloadCrmAttachment`),
BFF пускает `crm.leads` или `chats.external` от чтения и объект не проверяет сам.

**Первая линия по лидам (D17G-1; DECISIONS 2026-11-01 п. 1, гейт D1-7).** Раздел `crm.leads.triage` (только `full`) даёт CRM
`leads:triage` (+ `leads:read`, `stream:read`, `dashboard:read`, `kb:read`): разобрать лида и «Передать менеджеру» с запиской
(`POST /leads/{id}/actions/hand_over`, BFF `POST /crm/messages/{lead}/hand-over`), без «Забрать», ответа клиенту и «Вернуть
боту» (`crm.leads: full`). Кому передать — держатели `crm.leads: full` (`GET /leads/handover_targets`). Передача — та же
эскалация, что у бота: причина `handed_over`, записка в `reason_text`, `handed_by_user_id`, `request_type`; лид получает
ответственного, забрать её может только он. Вид «Моей очереди» первой линии — `triage_lead` («Разобрать лида»); менеджеру —
`take_lead` с заголовком «Новый лид от делопроизводителя».

Правила: словарь SPEC-v3 §2 — в именах полей и значениях; номера объектов — бизнес-номера; ошибки — `Error` с `source`;
агрегирующие ответы несут `sources`. Разрывы бэкендов, нужные экранам, меняют контракты CRM и ERP в том же PR, что и код
(`docs/architecture/integration-map.md` §7).

## 7. Версионирование

ADR-0016: у каждого файла контракта своя версия по semver; в пределах мажора — только добавления; ломающее — новый
мажор (`/v2` в пути API, `.v2` в типе события) и двойная публикация или обслуживание обоих на переходе; старый мажор
живёт ≥ 6 месяцев и ≥ 2 релизных поездов, помечается `Deprecation`/`Sunset`, после снятия — 410.

- **API** — префикс пространства (`/api/integration/v1`, `/api/portal/v1`, `/api/v1`); мажор в пути и в `info.version`
  совпадают. Ломающие изменения ловит `oasdiff` в `make contracts` и в CI (§7.1).
- **События шины** — мажор в типе и файле: `uz.railtech.<домен>.<сущность>.<действие>.v<N>` ↔
  `events/<домен>/<сущность>.<действие>.v<N>.json` (§9.6). В пределах `vN` — только новые необязательные поля и новые
  типы; всё прочее, в том числе расширение (новое значение enum, снятый `required`, ослабленные ограничения), — файл
  `v(N+1)`, издатель публикует оба типа, пока подписчики не перейдут. Машинная проверка — `scripts/events_compat.py` в
  `make contracts` и в CI (§9.6).
- **Старый вебхук §3** (поле `version` в теле) — в ERP снят (B3), приёмник CRM `/integrations/erp/events` удаляет B4.

### 7.1. Проверки машиной: `oasdiff`, `events_compat`, `documents_compat`

Обе проверки входят в `make contracts` (цели `openapi-compat` и `compat` в `packages/contracts/Makefile`), в `scripts/ci_local.sh
contracts` и в job «packages · contracts» CI. Сравнивают рабочее дерево с базой `CONTRACTS_BASE_REF`: CI задаёт её явно
(PR — вершина `origin/main`, то есть проверяется итог слияния; push в `main` — коммит до push); локально без переменной —
точка ответвления `HEAD` от `origin/main` (`git merge-base`; DECISIONS 2026-10-28): отставшая ветка не краснеет от чужих
слитых изменений и не делает merge `main` ради зелёного. `ci_local.sh` перед проверкой скачивает `origin/main`. Файла в базе нет — он новый, не ломающее. Красный результат
обойти нельзя: ни флагом, ни пропуском; можно только сделать изменение совместимым или поднять версию (до 1.0 — минорную,
с 1.0 — мажор).

| Что | Чем | Где правила |
|---|---|---|
| `openapi/*.yaml` — все файлы (с волны 12 их шесть, новый — `eds.yaml`), в том числе сгенерированные `erp-internal.yaml` и `crm.yaml` | `scripts/openapi_compat.py` → `oasdiff breaking`, закреплённая версия (одноразовый контейнер `tufin/oasdiff` с тегом и digest; свой бинарь — `OASDIFF_BIN`) | oasdiff: уровень ERR валит; WARN (например, удалено необязательное свойство запроса) печатается и не валит — решение лида, строже (`--fail-on WARN`) не включено |
| `events/**`, `bus/subscriptions.schema.json` | `scripts/events_compat.py` | §9.6: в пределах `vN` — только новые необязательные поля |
| `documents/**` (тело документа, каталог переменных) | `scripts/documents_compat.py` | §11: тела хранятся годами — в мажоре схема только расширяется; каждое тело-пример базы проходит схему head, semver растёт, коды каталога не удаляются |

**Что считается ломающим в OpenAPI (ERR).** Удалён путь или операция (без `deprecated: true` и даты `x-sunset` не ближе 180 дней от пометки —
«api-path-removed-without-deprecation», «api-path-removed-before-sunset»); удалено обязательное поле ответа; новое обязательное поле
или параметр запроса; удалено значение enum запроса; сменён тип; ужесточено ограничение. Полный список
с идентификаторами — документация oasdiff («breaking changes»); идентификатор проверки печатается в квадратных скобках.

**Как читать ошибку.**

```
openapi-compat: ломающие изменения относительно origin/main (…):
  - erp-integration.yaml [request-property-became-required] POST /api/integration/v1/handoff: the request property `x` became required
events-compat: ломающие изменения относительно origin/main (L8 — только новым файлом v(N+1)):
  - events/erp/quote.sent.v1.json #/properties/status: сужение enum, убраны ["viewed"]
```

Строка называет файл, идентификатор проверки, метод и путь (для событий — путь внутри схемы) и что изменилось. Код выхода 2
— проверка невозможна (нет базы: `git fetch origin main`; нет Docker и `OASDIFF_BIN`; битый файл исключений) — это не зелёное.

**Что делать с ломающим изменением.**

1. Можно ли сделать совместимо — новое необязательное поле вместо переименования, новый путь рядом со старым? Так и делайте.
2. **До 1.0** (`info.version` файла в head — 0.x; решение архитектора 2026-10-23: семвер до 1.0 разрешает ломать минором)
   ломающее (ERR) допустимо, если минорная версия head выше минорной базы: `0.2.4 → 0.3.0` — зелёный; `0.2.4 → 0.2.5` и
   версия без изменений — красный, в сообщении подсказка «поднимите минорную версию (до 1.0) или новый мажор»;
   понижение версии — ошибка; переход `0.x → 1.0.0` с ломающим допустим (первая стабильная). Правило «контракт раньше
   кода, обе стороны в одном PR» (ORCHESTRATOR §3 п. 3) остаётся: поднятая минорная не отменяет синхронную правку
   потребителей. Схем событий это не касается — для них по-прежнему только `v(N+1)` (§9.6).
   **Добавляющее изменение (нет ERR) версию не поднимает** — проверка этого не требует (владелец 2026-10-28, DECISIONS):
   прежнее «минор на PR» давало параллельным PR один и тот же номер и очередь слияния. Журнал версий в `info.description`
   не пополняется: что изменилось — в описании PR (раздел «Контракт»). Ломающий PR перед слиянием делает merge
   `origin/main` и проверяет, что его минор выше минора `main` (два ломающих PR с одним минором — второй поднимает ещё);
   иначе push в `main` покраснеет на той же проверке. Сгенерированные клиенты версию и описание не вшивают (шапка orval —
   `override.header` в `orval.config.ts`: только название), поэтому разница версий их не меняет.
3. **С 1.0** — новый мажор: путь `/v2/…` (API) или файл `…v2.json` (событие), `info.version` файла OpenAPI получает мажор 2;
   старый мажор остаётся и обслуживается ≥ 6 месяцев (ADR-0016), помечается `deprecated: true` и `x-sunset: ГГГГ-ММ-ДД`
   (не раньше чем через 180 дней) в схеме. Поднятая версия и пути `/v2` сами по себе ломающее старого мажора **не
   оправдывают** (двойная публикация): ERR допустим только для операции, которая в базе уже помечена `deprecated`, и для
   путей, которых в базе не было; ломка живой операции старого мажора остаётся красной. Сначала PR с `deprecated` и
   `x-sunset`, потом — перенос.
4. Снятие старого мажора после срока — операции уже `deprecated` с `x-sunset` в прошлом: oasdiff такое удаление пропускает.
5. Одноразовый случай без потребителей (например, внутренний вебхук, у которого уже нет вызывающей стороны): запись в
   `packages/contracts/openapi-breaking-exceptions.yaml` — файл, идентификатор проверки, путь, **причина** и срок `until`;
   запись видна в diff и проходит ревью. Исключение с истёкшим сроком — красное; неиспользуемое — предупреждение
   (удалите, когда изменение уже в `origin/main`). Для схем событий исключений нет: ломающее — только `v(N+1)`.

**`crm.yaml`.** OpenAPI CRM — такой же файл контракта, как `erp-internal.yaml`: его **генерирует CRM** (`make -C apps/crm
openapi` → `packages/contracts/openapi/crm.yaml`; руками не правится), он же вход orval CRM, Cabinet (типы формы лида) и
BFF (модели ответов CRM, `make -C apps/platform crm-models`). Свежесть проверяет `crm-lint` (CI) и стадия `crm` в
`ci_local.sh`: после `make openapi` в git нет диффа. Линт — `redocly.crm.yaml` (правила, невыполнимые без правки
бэкенда, выключены только для него). Правило мажора то же, что для остальных файлов (в том числе «поднятый мажор не оправдывает ломку живой операции»): внутренний API CRM `/api/v1`
меняется совместимо либо через `deprecated` и срок, либо записью в файл исключений.

### 7.2. ErrorCode — открытое множество (решение архитектора 2026-11-04, NOTIFY-1)

Коды ошибок портала (`ErrorCode` в `erp-portal.yaml`: `detail` и построчные `errors[].code`) — открытое множество по
образцу Zalando RESTful API Guidelines (`x-extensible-enum`): перечень — известные на сегодня коды, новый код
добавляется без смены версии и не ломает контракт. Поэтому в схеме `type: string` + `x-extensible-enum`, а не `enum`
(oasdiff не считает новое значение ломающим, исключений в `openapi-breaking-exceptions.yaml` не нужно). Клиент обязан
обрабатывать незнакомый код как общую ошибку по HTTP-статусу: Cabinet — `apiErrorKey` и `rowErrorKey`
(`apps/cabinet/src/api/errors.ts`), тест — `portal-client.test.ts`. Новый код по-прежнему попадает в перечень в том же
PR, что и код ERP (`portal/error_codes.py`, сверка — `portal/tests/test_error_codes.py`).

## 9. Шина rt_bus (события v2)

ADR-0014 (шина, правило «интеграции только через шину» — ORCHESTRATOR §3.14), ADR-0015 (владелец поля, домены),
ADR-0016 (версии); runbook `docs/history/runbooks/wave11-bus-v1.md`. Источник истины — файлы `packages/contracts/events/` и
`packages/contracts/bus/`; библиотека — `packages/rt-bus` (B1). Таблицы библиотеки: `rt_bus_outbox`, `rt_bus_delivery`,
`rt_bus_inbox`, `rt_bus_subscriber_state`.

### 9.1. Конверт (L1)

CloudEvents 1.0, structured mode, JSON; схема — `events/envelope.v1.json`.

| Атрибут | Обязателен | Значение |
|---|---|---|
| `specversion` | да | `"1.0"` |
| `id` | да | UUID события; ключ дедупликации inbox, заголовок `X-RT-Event-Id` |
| `source` | да | `rt://<сервис>`: `rt://crm`, `rt://erp`, `rt://eds`, `rt://platform-bff`; коннекторы — `rt://connector-<имя>` |
| `type` | да | `uz.railtech.<домен>.<сущность>.<действие>.v<N>` |
| `time` | да | момент события, RFC 3339 в UTC (`…Z`) |
| `datacontenttype` | да | `"application/json"` |
| `dataschema` | да | `rt://contracts/events/<домен>/<сущность>.<действие>/v<N>` |
| `tenant` | да | арендатор, v1 — `"railtech"` |
| `correlationid` | да | `X-Request-ID` исходного запроса или UUID; если нет — новый UUID |
| `data` | да | объект по схеме типа |
| `subject` | нет | объект события для человека (номер сделки, `client/42`), без персональных данных |
| `traceparent` | нет | W3C Trace Context |

Отправитель строгий: все обязательные атрибуты, `data` строго по схеме типа (`additionalProperties: false`). Читатель
терпимый: неизвестные атрибуты-расширения CloudEvents (имена `[a-z0-9]{1,20}`, значения — строка, число, булево)
допускаются и игнорируются; неизвестные поля в `data` подписчик игнорирует — при проверке `data` по своей копии схемы
ошибки `additionalProperties` не считаются отказом (модели `rt-contracts` для этого собраны с `extra="ignore"`), иначе
новое необязательное поле издателя ломало бы старого подписчика (L10). Других послаблений у приёмника нет: значение вне
enum, отсутствующее обязательное поле, нарушенное ограничение — 422 и `dead`; поэтому в `vN` разрешены только новые
необязательные поля (§9.6).

### 9.2. Типы и файлы (L2)

- Домены: `crm` (клиент, контакт, лид, обращения), `erp` (заявка, сделка, КП, договор, счёт, поставка, акт, документ),
  `eds`, `identity` (сотрудник; v1 живёт в CRM, `source` = `rt://crm`), `platform`. Сущность и действие — по одному
  сегменту snake_case: `uz.railtech.erp.delivery.line_accepted.v1`, `uz.railtech.erp.quote.acceptance_code_requested.v1`.
- Схема `data` типа — `events/<домен>/<сущность>.<действие>.v<N>.json` (JSON Schema 2020-12, `$id` повторяет путь:
  `https://railtech.uz/contracts/events/…`, поэтому относительные `$ref` разрешаются и по файлам, и по реестру `$id`).
  Общие определения домена — `events/<домен>/_defs.v<N>.json` (не тип).
- Пример полного конверта на каждый тип — `events/<домен>/examples/<сущность>.<действие>.v<N>.json`.
- AsyncAPI 3.0 — `events/asyncapi.yaml`: канал и сообщение на каждый тип, `payload` = конверт + `data` по файлу типа.
- Типы v1:

| Тип | Издатель → подписчики v1 | `data` |
|---|---|---|
| `uz.railtech.erp.<событие>.v1` — 22 события §3 и `contact.telegram_unlink_requested`, `contact.telegram_test_requested` (NOTIFY-1), `contact.security_notice_requested` (FX-4), `contact.new_device_notice_requested` | `rt://erp` → crm | прежнее тело §3 без `version`, `event`, `occurred_at`: `erp_company_id`, `crm_client_id`, `deal?`, `actor`, `payload` (определения — `erp/_defs.v1.json`) |
| `uz.railtech.crm.client.created.v1` / `client.updated.v1` | `rt://crm` → erp (`updated`) | снимок `client`: `crm_client_id`, `erp_company_id?`, `name`, `inn`, `segment`, `is_active`, `owner{crm_user_id, full_name}`, `updated_at`; `changed_fields?`; `actor` |
| `uz.railtech.crm.contact.created.v1` / `contact.updated.v1` | `rt://crm` → erp | снимок `contact`: `crm_contact_id`, `crm_client_id`, `erp_company_id?`, `full_name`, `position`, `phone_e164`, `email`, `telegram_user_id`, `telegram_username?`, `telegram_name?` (NOTIFY-1: какой аккаунт привязан), `is_primary`, `language?`, `preferred_channel?`, `updated_at` |
| `uz.railtech.crm.contact.deleted.v1` | `rt://crm` → erp | `crm_contact_id`, `crm_client_id`, `erp_company_id?`, `deleted_at`, `actor`; поздний `contact.created/updated` с `updated_at` ≤ `deleted_at` не применяется |
| `uz.railtech.crm.lead.created.v1` / `lead.updated.v1` / `lead.stage_changed.v1` | `rt://crm` → (Платформа, B5) | снимок `lead` без контактов и переписки: `crm_lead_id`, `crm_client_id?`, `display_name`, `company_name`, `stage`, `source` (+ `source_detail?` — точный источник вне перечня v1, CHAT-1: `cabinet` при `source: web`), `language`, `score`, `assigned_user`, `erp_request_id?`, `updated_at`; у `stage_changed` — `from`, `to`, `reason?` |
| `uz.railtech.crm.lead.erased.v1` | `rt://crm` → (Платформа, B5), erp (CHAT-1) | только `crm_lead_id`, `crm_client_id`, `erased_at`, `actor` и с CHAT-1 необязательное `cabinet {erp_company_id, scope, erp_contact_ids}` — чьи сообщения ленты кабинета стереть: `authors` — только сообщения этих контактов (автор — «Удалённый пользователь», текст удалён; лента, ответы менеджеров и коллеги остаются), `company` — стирание клиента целиком, вся лента до `erased_at`: лид обезличен по запросу, **подписчики обязаны стереть свои копии ПДн по лиду** |
| `uz.railtech.erp.cabinet.message_posted.v1` (CHAT-1) | `rt://erp` → crm | `erp_company_id`, `crm_client_id?` (null — сопоставления нет, сообщение не теряется), `actor` (client), `payload`: `erp_message_id`, `client_message_id`, `author {erp_contact_id, crm_contact_id?, name}`, `company_name`, `text`, `context? {kind, erp_id, number}`, `posted_at`; текст на шине (ADR-0023) |
| `uz.railtech.crm.cabinet.message_sent.v1` (CHAT-1) | `rt://crm` → erp | ответ менеджера в чат кабинета: `message_id`, `crm_lead_id`, `crm_client_id?`, `erp_company_id`, `text`, `manager_name?`, `sent_at`, `actor`; ERP — строка ленты, идемпотентно по `message_id` |
| `uz.railtech.crm.lead.merged.v1` | `rt://crm` → (Платформа, B5) | `lead` — снимок выжившего, `merged_lead_id` — поглощённый лид (в CRM его больше нет), `actor` |
| `uz.railtech.crm.lead.message_added.v1` (D1-1) | `rt://crm` → platform-bff (только он; ERP и EDS — нет) | сигнал без текста: `crm_lead_id`, `crm_client_id?`, `message_id`, `direction` (`in`/`out`), `author` (`lead`/`bot`/`manager`/`system`), `channel`, `has_attachments`, `handoff` (лид не у бота), `crm_assigned_user_id?`, `sent_at`, `actor`; текста, вложений и контактов нет — переписку читают API CRM с правами сотрудника |
| `uz.railtech.identity.user.created.v1` / `user.updated.v1` | `rt://crm` → platform-bff, eds | снимок `user`: `crm_user_id`, `email`, `full_name`, `position`, `language`, `is_active`, `platform_roles`, `systems`, `erp_role_codes?`, `permissions?` (`{eds: [код EDS]}`, код — строка по шаблону, не перечень; нет поля — доступа к EDS нет; волна 12 — §10.4), `is_service?` (RESP-2: служебная учётная запись — её не предлагают человеком в списках выбора и «кто может», не назначают и не оповещают; нет поля — `false`; в ERP тот же признак приходит провижинингом, `ProvisionUserRequest.is_service`), `deputy?` (SIGN-2, ADR-0024 п. 2: замещение на период — `{crm_user_id \| null, date_from, date_to}`, включительно; нет поля или `null` — замещения нет; переводит задачу подписи, прав не даёт), `updated_at` |
| `uz.railtech.identity.user.deactivated.v1` | `rt://crm` → platform-bff, eds | `crm_user_id`, `reason?`, `actor` |
| `uz.railtech.erp.company.updated.v1` (СУЩ-2.7) | `rt://erp` → crm, eds (EDS — только `is_test`, ТЕСТ-1) | снимок реквизитов компании-контрагента при их изменении в ERP (ADR-0028 п. 6): `erp_company_id`, `actor?`, `company` — `name`, `inn`, `registration_number`, `country` (ISO 3166-1 alpha-2), `legal_address`, `updated_at`, `do_not_work?` (Х-8: отметка «Не работать» — `reason`, `set_by`, `set_at`, `until`; `null` — нет или снята; поля нет — отметка не меняется); `is_test?` (ТЕСТ-1: «Тестовая» — булево; поля нет — отметка не меняется; подписчики: CRM — `clients.is_test`, EDS — `company_marks`); своя компания не публикуется; CRM обновляет название, ИНН, страну и рег. номер клиентов с этой ссылкой и не применяет более старый снимок |
| `uz.railtech.erp.company.client_role_removed.v1` (NOT-CLIENT-TAIL) | `rt://erp` → crm | «Не клиент»: ERP сняла сопоставление компании с клиентом CRM. `erp_company_id`, `crm_client_id`, `actor`. CRM снимает со своего клиента `erp_company_id`, убирает его из рабочих списков (`is_active = false`) и пишет в журнал (`client.role_removed`); повтор и клиент, уже отвязанный или перенесённый на другую компанию, ничего не меняют |
| `uz.railtech.erp.letterhead.updated.v1` (W18A-P4) | `rt://erp` → eds (platform-bff — по маске, без подсказок; crm — проекция для подписи и колонтитула писем, MAIL-SIG-1) | снимок бланка своей компании при сохранении «Компания и бланки»: `erp_company_id`, `actor?`, `letterhead` — `company_name` (юридическое, для реквизитов и колонтитула письма), необязательное `brand_name` (название продукта — короткое, без «ООО»: вкладка, вход, буквы логотипа, бот, шапка кабинета и письма; нет поля — берётся `company_name`), `inn`, `legal_address`, `bank_details`, `signatory_name`, `signatory_position`, `footer_text`, `accent_color`, `font_family`, `logo` (`content_type`, `data_base64`, `sha256`, `size` ≤ 512 КиБ) или `null` с `logo_omitted`; необязательное `translations` — бланк на `uz` и `en` (`company_name`, `legal_address`, `signatory_position`, `footer_text`; только заполненные; TPL-3, план 2.7); необязательное `contacts` — `phone`, `email`, `website`, `country`, `logo_version` карточки компании (MAIL-SIG-1; CRM берёт из них и `brand_name`, телефон, сайт, адрес для текстов бота — копий в настройках CRM нет); EDS и CRM не применяют более старый снимок |
| `uz.railtech.erp.numbering.updated.v1` (SET-01, DM-NUMBERING-1) | `rt://erp` → eds (platform-bff — по маске, без подсказок) | настройка нумерации реестра: `registry` — по видам EDS (`letter_in`, `outgoing`, `memo`, `application`, `report`, `import`) только заданные человеком `label` (латиница и цифры, до 16 знаков) и `template` (только `import`). ERP — единственный источник, `number_labels` EDS — копия для выдачи номера (работает при лежащей ERP). Применяются присланные виды, остальные не трогаются: пустой `registry` ничего не меняет. Пишет настройку только ERP (право `team.manage`). Более старое событие (по `written_at`, без него — по `time`) не применяется. Выданные номера и счётчики не затрагиваются |
| `uz.railtech.eds.numbering.snapshot.v1` (SET-01, DM-NUMBERING-1) | `rt://eds` → erp (platform-bff — по маске) | перенос настроенного в EDS до переезда записи, при старте воркера EDS: `if_absent` — значения, отличные от умолчаний (ERP кладёт только то, чего у неё нет); `apply` — строки копии со временем последней записи (ERP принимает, только если оно новее известного ей). После приёма ERP публикует `erp.numbering.updated`. Ничего не принято, а копия в снимке расходится с настройкой ERP — ERP публикует настройку ещё раз с тем же временем записи, и копия выправляется (EDS шлёт снимок только при старте, поэтому зациклиться нечему). Повтор безопасен |
| `uz.railtech.erp.signing.withdrawn.v1` (SIGN-ORDER-2) | `rt://erp` → eds (platform-bff — по маске) | ERP сняла открытый запрос подписи: `object` (вид, id, номер, `version` — тот же, что в `signing.requested`), `requested_at`, `withdrawn_at`, `reason`. EDS закрывает маршрут только этой редакции; подписанный не трогается; пришедшее раньше запроса запоминается |
| `uz.railtech.erp.quote.ready_for_approval.v1` | `rt://erp` → eds (platform-bff — подсказка) | КП готово к одобрению директором (EDS-03): `erp_company_id`, `crm_client_id` (может быть `null`), `deal`, `actor`, `payload` — снимок КП (`QuoteReadyForApproval`: номер, версия, сумма, валюта, себестоимость, маржа %, порог маржи резолюции, нужные и собранные визы — кто и когда, срок); **CRM не подписана** (себестоимость и маржа). `uz.railtech.erp.deal.lost.v1` EDS тоже читает (ЛХ-2): закрытая заявка снимает открытый круг одобрения КП по ней |
| `uz.railtech.eds.*.v1` — 16 типов: 8 — §10.2, `mail.requested` — §9.9, `notice.requested` (P8b), `signing_authority.expiring` (SIGN-2) и `document.notice_requested` (СЦ-9) и `signing.visas_changed` (Х-1), `document.notice_resolved` (КОЛОКОЛ-1), `import.registered` (ИМП-1а), `import.reread_requested` (ИМП-2, без тупика) — ниже | `rt://eds` → erp (`letter.resolved`, `letter.rejected`, `approval.decided`), crm (`mail.requested`, `notice.requested`, `signing_authority.expiring`, `document.notice_requested`, `document.notice_resolved`), platform-bff (все) | письма, документы реестра, маршруты согласования (`events/eds/_defs.v1.json`) |
| `uz.railtech.erp.mail.requested.v1`, `uz.railtech.eds.mail.requested.v1` (W18A-P1) | `rt://erp`, `rt://eds` → crm (platform-bff получает по маскам и подсказок не даёт) | запрос письма почтовому сервису CRM: `request_key`, `purpose`, `to`, `reply_to?`, `subject`, `language?`, `ref?`, `notify?`, `attachments?` (метаданные), `content` (`alg = fernet-pair-v1`, шифртекст) — §9.9 |
| `uz.railtech.eds.notice.requested.v1` (P8b, SPEC-v3 §3.2a) | `rt://eds` → crm (platform-bff — подсказка `notifications`, `counters`, `queue` по маске) | уведомление сотрудникам по поручениям входящих: `notice_key`, `kind` (`instruction_assigned`, `instruction_reminder`, `instruction_overdue`, `extension_requested`, `extension_decided`, `acquaint_requested`, `letter_executed`), `recipients` (`crm_user_id`), `title`, `subtitle?`, `letter` (`LetterRef`), `due?`, `actor`, `document?` (`NoticeDocumentRef`, EDS-REPLY-1: ответ на входящее — колокольчик ведёт в карточку исходящего, `object_kind = document`; те же виды v1, расширение видов — `v2`, Q-EDS-REPLY-1). Текст (RU) готовит EDS; CRM доставляет: строка колокольчика `staff_notifications` (`kind = eds.<kind>`, объект `letter`, вкладка «Решения» или «Система») и Telegram привязавшим его (элементы `staff` в `erp_event_notices`, после коммита). Неизвестный или отключённый получатель пропускается; повтор доставки — один эффект (inbox) |
| `uz.railtech.eds.signing_authority.expiring.v1` (SIGN-2, ADR-0024 п. 1) | `rt://eds` → crm | напоминание держателям права `signing.manage`: полномочие подписи (доверенность, приказ со сроком) заканчивается через ≤ 14 дней: `notice_key`, `recipients` (`crm_user_id`), `title`, `subtitle?`, `authority` (`eds_authority_id`, `holder`, `basis`, `basis_number?`, `valid_to`, `days_left`), `actor`. Одно напоминание на полномочие и дату окончания (перенос срока разрешает новое). CRM доставляет как `notice.requested`: колокольчик (`kind = eds.signing_authority_expiring`, вкладка «Решения», без объекта) и Telegram (`app/services/eds_notices.py`); повтор доставки — один эффект (inbox) |
| `uz.railtech.eds.signing.visas_changed.v1` (Х-1, ADR-0025) | `rt://eds` → erp (platform-bff — по маске) | состояние виз маршрута подписи коммерческого документа после изменения (открыт, виза поставлена, возвращена, некому визировать): `object` (`kind`, `object_id`, `number`, `version` — редакция из запроса), `visas[]` (`permission`, `label`, `role`, `status`: `pending`/`approved`/`returned`/`no_holder`), `all_approved`, `changed_at`, `actor`; ERP хранит проекцию у запроса подписи, не применяет событие старее применённого и не отправляет договор клиенту, пока для текущей редакции не `all_approved` |
| `uz.railtech.eds.document.notice_requested.v1` / `.v2` (СЦ-9; v2 — ГЛ-0 и ГЛ-2, EDS публикует v2, CRM принимает обе) | `rt://eds` → crm (platform-bff — подсказка по маске) | уведомление по документу без входящего письма: `notice_key`, `kind` (`memo_decided` — директор согласовал или отклонил; `memo_paid` — оплата отмечена; оба — автору служебной записки, заявления, отчёта, если решил и оплатил не он сам; `letter_sign_requested` — проект исходящего письма передан, подписанту; `letter_signer_missing` — подписать некому, держателям `signing.manage`; `letter_signed` — письмо подписал другой сотрудник, автору, только письма не в ответ на входящее; `letter_sign_withdrawn` — автор отозвал письмо с подписи, бывшему подписанту, без ссылки на документ; `approval_reminder` — автор напомнил о шаге согласования, текущему согласующему; ГЛ-2 — уведомления о задачах «Главной»: `approve_quote` — КП ждёт решения, держателям права решения; `resolve_letter` — входящее письмо ждёт резолюции, адресату; `approve_memo` и `pay_memo` — шаг «Директор» или «Бухгалтер» маршрута служебки пришёл к сотруднику; `sign_commercial` и `visa_commercial` — шаг «Подписать» или визы коммерческого документа; `rework_document` — документ вернули автору; объект — `document`, `letter` (`LetterRef`) или `approval` (`eds_approval_id`, `template` `quote`/`signing`, `number`), минимум один; одно уведомление на приход задачи, ключ — шаг маршрута или письмо), `recipients` (`crm_user_id`), `title`, `subtitle?`, `document` (`NoticeDocumentRef` из `_defs.v2.json`: `eds_document_id`, `number` или `null`, `subject`), `actor`. Возврат на доработку не дублируется: он остаётся строкой «Доработать» в «Моих задачах». CRM доставляет как `notice.requested`: колокольчик (`kind = eds.<kind>`, вкладка «Решения» для `letter_sign_requested` и `letter_signer_missing`, иначе «Система»; объект — `document`) и Telegram; у `letter_signer_missing` ссылка ведёт в Настройки → Права подписи. Telegram: решения (`letter_sign_requested`, `approve_quote`, `resolve_letter`, `approve_memo`, `pay_memo`, `sign_commercial`, `visa_commercial`) — по `notify_decisions` сотрудника (по умолчанию включено), прочие виды — по `notify_tasks` (по умолчанию выключено), `rework_document` — только колокольчик. Строку колокольчика гасит `document.notice_resolved` (ниже). Повтор доставки — один эффект (inbox) |
| `uz.railtech.eds.import.registered.v1` (ИМП-1а, ADR-0034 §4 п. 1) | `rt://eds` → platform-bff (по маске); подписчик ERP (ИМП-1б) читает файл по `GET /api/v1/service/imports/{import_id}/file` | EDS зарегистрировал импорт: `import_id` (постоянный ключ связей и повтора; номер меняется, `import_id` — никогда), `number`, `type_hint` (код типа или `null`), `file` (`eds_file_id`, `version`, `name`, `content_type`, `size`, `sha256`), `source` (`kind` `platform`/`cabinet`/`mail`, `ref?`), `author` (`kind` `employee`/`cabinet`, `ref`), для письма из почты (ИМП-4) ещё необязательные `parts[]` (`position`, `number` вида `<номер>/<n>`, `file`) — вложения; вложение с уже сохранённым sha256 ссылается на прежний файл-оригинал (`eds_file_id` тот же), второй копии нет; `file` письма — его текст с заголовком (`.txt`). Публикуется в транзакции регистрации; повтор регистрации с тем же `import_id` события не даёт |
| `uz.railtech.eds.import.reread_requested.v1` (ИМП-2, ADR-0034 §1 «одним нажатием») | `rt://eds` → erp (сброс итога чтения и новое чтение), platform-bff (по маске) | Человек выбрал тип файла или просит прочитать заново: `import_id`, `type_code` (код типа; `null` — прежняя подсказка). Публикуется в транзакции перехода импорта в «Разбирается»; повтор того же выбора над читающимся импортом события не даёт. ERP сбрасывает строки и итог черновика, берёт `type_code` как подсказку, читает файл заново и публикует `erp.import.parsed`; итог чтения с прежней подсказкой, пришедший после выбора, отбрасывается. Тем же типом прочитанный импорт («Ждёт проверки» со строками) не перечитывается (409 `already_read`), а ERP, получив тот же файл (sha256) другим импортом с тем же типом, берёт строки уже прочитанного черновика: модель не зовётся. Импорт без строк ERP сообщает как `unreadable` с причиной (`type_unknown`, `no_rows`, `ai_unavailable`, `ai_budget_exhausted`, `ai_policy_strict_scan`), а не как «Ждёт проверки» |
| `uz.railtech.erp.import.parsed.v1` (ИМП-1б, ADR-0034 §4 п. 2) | `rt://erp` → eds (состояние и проекция типа), platform-bff (по маске); CRM — нет | ERP прочитала файл импорта и завела черновик разбора: `import_id`, `part_id` (`null` — импорт целиком), `state` (`awaiting_review` «Ждёт проверки» / `unreadable` «Не прочитан»), `proposed_type_code` (предложение, не подтверждение: у EDS `type_confirmed` остаётся false), `rows_count`, `proposals_count`, `reason` (код: `file_empty`, `file_unsupported`, `file_too_large`, `file_unavailable`, `read_failed`; при чтении кодом — `ai_unavailable`, `ai_budget_exhausted`, `ai_policy_strict_scan`). Публикуется в транзакции обновления черновика; повтор события и повтор `eds.import.registered` второго черновика и второго события не дают (ключ — `import_id`). Строк и персональных данных нет Для прежнего входа (`legacy:…`, ИМП-1б-2) итог публикует ERP по окончании «Проверить» прайса и «Разобрать заявку» (при регистрации итога нет): `author_ref` — автор запроса, EDS принимает такой итог только от автора, `reason` — код отказа строчными (`name_column_not_found`, `ai_extract_failed`, …) |
| `uz.railtech.erp.import.applied.v1` (ИМП-1б-2, ADR-0034 §4 п. 3, §6) | `rt://erp` → eds (ссылки «Создано», тип и «Завершён»); platform-bff по маске, CRM — нет | ERP применила принятое по импорту реестра: `import_id`, `part_id`, `author_ref` (CRM-идентификатор применившего: EDS применяет итог только к открытому импорту прежнего входа этого автора, чужой, отменённый, не прежнего входа и без автора — нет), `type_code` (подтверждённый тип: `price_list`, `request`), `records` (созданное и обновлённое: `kind` — `catalog_item` / `supplier_price` / `request_line`, `id` в ERP, `label` для показа, `parent_ref` — карточка каталога для цены и номер заявки для строки, `action`; не больше 200 записей вида) и `totals` (всего по видам). Публикуется в транзакции записи карточек, цен и строк (откат — события нет); у карточек и цен начало `import` с этим `import_id`. EDS: ссылки с ключом «импорт и запись» (повтор вторых ссылок не даёт), остаток сверх списка — строка `rest`, состояние «Завершён». Содержимого файла нет |
| `uz.railtech.erp.import.cancelled.v1` (ADR-0034 §2, «Отменить созданное») | `rt://erp` → eds (состояние «Отменён», снятие ссылок «Создано»); platform-bff по маске, CRM — нет | ERP отменила импорт реестра и удалила неиспользованные цены и черновики карточек: `import_id`, `part_id`, `author_ref` (CRM-идентификатор автора черновика: EDS отменяет только открытый или завершённый импорт сотрудника с этим автором, чужой, не сотрудника и без автора — нет), `cancelled_by` (CRM-идентификатор того, кто отменил), `cancelled_at`, `removed_records` (вид и id каждой удалённой записи; обновлённые импортом живые записи сюда не входят). Публикуется в транзакции удаления (откат — события нет). EDS: состояние «Отменён», ссылки снимаются только на записи из `removed_records` (удалённая запись из строки «ещё N» уменьшает N), в журнале — «созданное отменено» с автором отмены и временем, повтор ничего не меняет. Содержимого файла нет |
| `uz.railtech.eds.document.notice_resolved.v1` (КОЛОКОЛ-1) | `rt://eds` → crm | задание больше не ждёт сотрудника: `reason` (`done`, `cancelled`, `reassigned`), `notice_keys` (ключи исходных `notice_requested`: точно или как начало до `:`) или `object` (`kind` `approval`/`document`/`letter`, `id`) с `kinds?` — для строк без ключа, `recipients?` (снять только у них), `actor`. CRM помечает строки колокольчика прочитанными — «Требуют действия» их больше не считает. Повтор безвреден. Тот же механизм у шага маршрута, письма на резолюции и подписи исходящего |
| `uz.railtech.erp.partner.client_requested.v1` (PART-CRM, решение владельца 2026-11-04) | `rt://erp` → crm (platform-bff — подсказка) | партнёр (изготовитель, поставщик) приглашён в кабинет, компания ещё не сопоставлена клиенту CRM: `erp_company_id`, `company` (название; ИНН либо пара `country` + `registration_number` для нерезидента; адрес, сайт, язык), `contacts[]` — активные контакты с e-mail (`erp_contact_id`, `full_name`, `email`, `phone?`, `language`), `actor`, `invited_by_crm_user_id?`. Публикуется в транзакции приглашения и повторно при каждом следующем, пока сопоставления нет; CRM дедуплицирует по id события и `erp_company_id`. CRM — источник правды по клиентам: это единственная передача «клиент → CRM» из ERP, прежнее направление (CRM → ERP, `POST /clients/handoff`) не меняется |
| `uz.railtech.crm.partner.client_resolved.v1` (PART-CRM) | `rt://crm` → erp (platform-bff — нет) | ответ на `partner.client_requested`: `erp_company_id`, `status`, `crm_client_id`, `matched_by?` (`erp_company_id`, `inn`, `registration_number`, `created`), `conflict_erp_company_id?`, `contacts[] {erp_contact_id, crm_contact_id}`, `actor`. Только идентификаторы. `linked` — клиент создан, найден по `erp_company_id` или найденного по ИНН / паре «страна + рег. номер» подтвердил менеджер CRM (или он решил завести нового): ERP ставит `CrmClientMapping`, тип `CLIENT`, сопоставление контактов, публикует отложенные заявки. `pending_confirmation` — по ключу найден существующий клиент без сопоставления: CRM ничего не меняет и просит менеджера подтвердить (совпадение по ключу — предложение слияния человеку, не автопривязка); ERP показывает «ждёт подтверждения менеджера», без сопоставления и без `CLIENT`. `conflict` — найденный клиент сопоставлен другой компании ERP: ничего не перезаписано, журнал и уведомление в CRM; ERP запоминает состояние. Штатные `crm.client.created/updated` и `crm.contact.*` CRM публикует как обычно |
| `uz.railtech.erp.partner.client_rejected.v1` (PART-CRM) | `rt://erp` → crm (platform-bff — подсказка) | ERP не приняла `linked`: клиент CRM в ERP уже сопоставлен другой компании (`other_erp_company_id`). `erp_company_id`, `crm_client_id`, `reason` (`client_mapped_to_other_company`), `other_erp_company_id?`, `actor`. CRM снимает со своего клиента `erp_company_id`, пишет в журнал (`client.partner_released`) и уведомляет ответственного |
| `uz.railtech.crm.ai_policy.changed.v1` (PD-BIZ, DECISIONS 2026-11-03) | `rt://crm` → eds (platform-bff, erp — нет) | политика защиты данных для ИИ при сохранении раздела «ИИ» настроек CRM: `pii_policy` (`business` — «Деловая», по умолчанию; `strict` — «Строгая»), `changed_at`, `actor`; снимок целиком, более старый `changed_at` не применяется; CRM публикует его и повторно при каждом старте воркера (идемпотентно, `changed_at` = время сохранения настройки); пока событие не приходило, EDS ведёт себя как «Строгая». Данных людей и компаний нет |
| `uz.railtech.crm.import.submitted.v1` (ИМП-4, ADR-0034 §4 п. 5, L2) | `rt://crm` → eds (platform-bff, erp — нет) | сотрудник нажал «Импорт» у письма во «Входящей почте»: `import_id` (постоянный ключ, назначает CRM; повтор нажатия — тот же, события нет), `mail {id, message_id}`, `attachments[]` (опись вложений: `index`, `name`, `content_type`, `size`, `sha256` байтов из хранилища CRM на момент нажатия), `type_hint` (`letter_in`), `author {kind: employee, ref}`. Текста письма в событии нет, байтов вложений тоже: EDS читает их по `GET /api/v1/service/mail/{import_id}` и `…/attachments/{index}` CRM (служебный токен `SERVICE_TOKEN_EDS_TO_CRM`, только чтение), сверяет sha256 каждого полученного вложения с описью (не совпало или не объявлено — вложение пропускается), регистрирует импорт с этим `import_id` (источник `mail`, `source.ref = mail:<id>`) и публикует `eds.import.registered`; письму в CRM номер дописывает приёмник `eds.import.registered`, второго обращения не заводится. Само по приходу письмо в импорт не уходит |
| `uz.railtech.crm.company_profile.changed.v1` (задача «Н3a2», 2026-11-13; **устарело, MAIL-SIG-1: CRM не публикует**, название ведёт бланк ERP; схема и подписка ERP — до шага «сжатия») | `rt://crm` → erp | раздел «Компания» настроек CRM (общая настройка ансамбля, FIX-42) сохранён или сброшен: `name`, `phone`, `site`, `address`, `changed_at`, `actor`; снимок целиком, более старый `changed_at` не применяется; CRM публикует его и повторно при каждом старте воркера. ERP пишет название в `SystemSetting.platform_name` (письма, документы) и отдаёт кабинету публично `GET /api/portal/v1/operator` |
| `uz.railtech.crm.bot.changed.v1` (2026-11-16) | `rt://crm` → erp | процесс бота CRM узнал своё имя у Telegram (`getMe`): `username` (без @), `changed_at`, `actor`. CRM — единственный источник имени бота ансамбля; публикует при новом имени и повторно при каждом старте воркера; более старый `changed_at` не применяется. ERP пишет имя в `SystemSetting.telegram_bot_username`: ссылка привязки Telegram в кабинете и `bot_username` в `GET /api/portal/v1/operator` (вход через Telegram, «Я новый клиент», ссылки на бота). Своих настроек имени у ERP и кабинета нет |
| `uz.railtech.crm.mail.sent.v1`, `uz.railtech.crm.mail.failed.v1` (W18A-P1) | `rt://crm` → erp (EDS подпишется, когда итог понадобится — B-W18AP1-1) | итог запроса с `notify`: `requester`, `request_key`, `purpose`, `ref?`, `email_log_id`, `attempts`, `sent_at` либо `failed_at` + `reason` (+ `detail`); ни текста, ни адресов. Отчёт о недоставке, пришедший после `sent`, даёт повторный `mail.failed` с причиной отчёта (`mailbox_not_found`…): ERP помечает письмо «не доставлено» и сообщает отправителю (УВ-2) |
| `uz.railtech.crm.document_link.delivery_failed.v1` (OUT-D) | `rt://crm` → erp | бот не доставил ссылку документа из `document_link.telegram_requested` (`kind=link`): `link_id`, `reason`, `failed_at` — без ссылки, адресов и имён; успех не возвращается, повтор временных сбоев — на стороне шины ERP |

События CRM и identity — снимки (event-carried state transfer): подписчик заменяет проекцию целиком по внешнему
идентификатору; снимок с `updated_at` старше применённого не применяется (доставка может прийти не по порядку). Только
поля, которыми владеет CRM (ADR-0015), и внешние идентификаторы; паролей, токенов, хэшей и одноразовых кодов нет
(проверяется тестом). Телефоны и e-mail в событиях CRM издатель нормализует до публикации (телефон — E.164,
e-mail — без пробелов, по формату `email`; схема проверяет формат): снимок строит `app/bus/snapshots.py` (B4), значение,
которое не приводится к виду схемы, не публикуется (`null`), а изменение из-за него не падает.

`payload.code` события `uz.railtech.erp.quote.acceptance_code_requested.v1` — секрет и для подписчика, и для издателя:
подписчик не пишет его в ленту, журналы, inbox и логи; у издателя в outbox и журнале доставок он хранится маской
(stash `rt_bus`, B1), открытое значение существует только в момент доставки.

**«Показывать тестовые» (ТЕСТ-2).** Тестовые компании (ТЕСТ-1) скрыты в рабочих выборках ERP, CRM и EDS по умолчанию. Сотрудник с
включённым `users.show_test` (CRM, свой профиль, в журнал) получает от BFF `?test=all` на каждом запросе к бэкендам: BFF решает по
снимку профиля в сессии и сам отбрасывает `test=all` из строки запроса браузера у тех, у кого переключатель выключен (`test=only` —
только вкладка «Тестовые» контрагентов). Бэкенды читают параметр на запросе (ERP — `parties.test_companies.TestScopeMiddleware`, CRM —
`app.test_scope`), поэтому он действует и в списках, и в счётчиках; строки тестовых компаний несут `is_test: true`. Параметр общий для
всего чтения и в схемах OpenAPI отдельных операций не объявлен; бэкенды наружу не публикуются. Доставка сотрудникам по записям тестовых
компаний идёт через шлюз в каждом домене: получает только сотрудник с `users.show_test`. CRM — `test_delivery.deliver_staff`
(колокольчик и Telegram по событиям ERP и EDS); EDS ставит `is_test` на события уведомлений; ERP — `Notification.objects`
(строка, живой пуш) и `notifications.gate.staff_recipients` (письма сотрудникам); флаг в ERP — копия из CRM, приходит с
провижинингом (`ProvisionUserRequest.show_test`). Уведомление о сделке без `deal=` ERP не создаёт.

### 9.3. Доставка и подпись (L3, L4)

`POST <endpoint подписчика>` (путь `/bus/v1/events`), `Content-Type: application/cloudevents+json`, тело — конверт.

| Заголовок | Значение |
|---|---|
| `X-RT-Publisher` | имя издателя: `crm`, `erp`, … |
| `X-RT-Event-Id` | `id` конверта |
| `X-RT-Timestamp` | UTC ISO 8601 момента попытки; при каждом повторе подпись пересчитывается |
| `X-RT-Signature` | `sha256=<hex HMAC-SHA256(secret, f"{X-RT-Event-Id}.{X-RT-Timestamp}.{raw_body}")>` |
| `traceparent` | из конверта, если есть |
| `X-Request-ID` | `correlationid` конверта |

Секрет пары «издатель → подписчик» — `RT_BUS_SECRET_<ИЗДАТЕЛЬ>_<ПОДПИСЧИК>` (верхний регистр, `-` → `_`; несколько через
запятую: первым подписывают, принимают любой — ротация без простоя). Сервис может подставить свой поставщик секретов
(сопряжение в БД). Приёмник: окно `|now − X-RT-Timestamp| ≤ 300 с`.

**Секрет пары CRM ↔ ERP без правки сопряжения (L12).** Поставщик секретов сервиса берёт `RT_BUS_SECRET_<ИЗДАТЕЛЬ>_<ПОДПИСЧИК>`
из окружения, если он задан; иначе выводит направленный секрет из секрета вебхуков сопряжения (каждого действующего — для
ротации; первый подписывает, принимается любой): `hex(HMAC-SHA256(webhook_secret, "rt-bus/v1/{издатель}->{подписчик}"))`,
например `"rt-bus/v1/erp->crm"` для событий ERP и `"rt-bus/v1/crm->erp"` для событий CRM. При ротации сопряжения ERP хранит и прежний секрет на переходный срок (как прежний токен CRM→ERP, по умолчанию 1 час): события,
подписанные им, принимаются, без 401. Секрет вебхуков по шине не ходит и в подписи не участвует, обе стороны считают пару сами; ERP берёт его из сопряжения (`ServiceCredential`, шифровано), иначе из
`ERP_WEBHOOK_SECRET`, CRM — из «Подключения → ERP». Остальным парам (platform-bff, заглушки, коннекторы) секрет нужен только в
окружении: пока его нет, доставка откладывается на 5 минут без засчитанной попытки и неподписанной не уходит.

### 9.4. Ответы приёмника и повтор

| Ответ приёмника | Когда | Отправитель |
|---|---|---|
| 2xx | принято; в т. ч. повтор `id` (без обработки) и `skipped` — неизвестный тип или версия выше поддерживаемой | доставлено |
| 401 | нет или неверная подпись, неизвестный издатель, вне окна 300 с | повтор по расписанию |
| 400 | не конверт, битый JSON; домен типа не принадлежит издателю пары (`foreign_type`, §9.5) | сразу `dead` |
| 422 | `data` известного типа не по схеме | сразу `dead` |

Отправитель: 400, 404, 410, 413, 415, 422 — сразу `dead` (повтор не поможет; «повторить» из журнала доступно);
остальное (401, 408, 409, 429, 5xx, сеть, таймаут) — повтор `30 с, 2 мин, 10 мин, 1 ч, 6 ч, 24 ч` с jitter, затем
`dead`; предохранитель на подписчика (5 ошибок подряд — пауза 5 мин).

### 9.5. Подписки (L5)

`packages/contracts/bus/subscriptions.yaml` (схема — `subscriptions.schema.json`); путь у сервисов — `RT_BUS_SUBSCRIPTIONS`.

```yaml
version: 1
subscribers:
  - name: crm                                   # уникальное имя подписчика
    endpoint: http://crm-api:8000/bus/v1/events # адрес во внутренней сети
    endpoint_env: RT_BUS_ENDPOINT_CRM           # необязательно: переопределение адреса из окружения
    enabled: true                               # необязательно, по умолчанию true; false — остановлен, события копятся в ожидании
    drop: false                                 # необязательно, по умолчанию false; с enabled: false — события за время остановки не копить
    types: ["uz.railtech.erp.*.v1"]             # маски fnmatch по полному типу, версия входит в маску
```

Издатель доставляет подписчику только свои события (по `source`) и не доставляет себе. Новый подписчик — строка в файле
и секрет пары в окружении, без правки кода сервисов. `enabled: false` останавливает отправку, но не теряет события (раскладка
создаёт доставки в ожидании, после `enabled: true` они уходят по порядку); `drop: true` вместе с `enabled: false` — для заглушек,
которым прошлое не нужно (строки не создаются; `rt-bus.md` §5).

**Принадлежность типа издателю.** Приёмник принимает событие, только если домен типа `uz.railtech.<домен>.…` принадлежит
издателю пары: `crm` — `crm` и `identity`, `erp` — `erp`, `eds` — `eds`, `platform-bff` — `platform` (таблица —
`BusConfig.publisher_domains`); иначе 400 `foreign_type` (`rt-bus.md` §6). Подписки v1: `crm` ← события ERP по сущностям (`act`, `contract`, `deal`, `delivery`, `document`, `invite`,
`invoice`, `request` — маской `uz.railtech.erp.<сущность>.*.v1`, КП — пять типов поимённо), то есть все типы ERP, кроме
`quote.ready_for_approval` (волна 12: себестоимость и маржа адресованы EDS); `erp` ← `uz.railtech.crm.client.updated.v1`,
`uz.railtech.crm.contact.*.v1` (ERP обновляет проекции компании и контактов, B4) и с волны 12 `uz.railtech.eds.letter.resolved.v1`,
`uz.railtech.eds.letter.rejected.v1`, `uz.railtech.eds.approval.decided.v1`, с W18A-P1 — `uz.railtech.crm.mail.*.v1` (итог письма);
`crm` с W18A-P1 ещё и ← `uz.railtech.erp.mail.requested.v1`, `uz.railtech.eds.mail.requested.v1` (§9.9), с P8b — ←
`uz.railtech.eds.notice.requested.v1` (колокольчик и Telegram сотрудникам по поручениям входящих), с SIGN-2 — ←
`uz.railtech.eds.signing_authority.expiring.v1` (напоминание об окончании полномочия подписи), с СЦ-9 — ←
`uz.railtech.eds.document.notice_requested.v1` (решение, оплата, подпись по документам без входящего), с CHAT-1 — ←
`uz.railtech.erp.cabinet.message_posted.v1` (сообщение кабинета в беседу канала `cabinet`), а `erp` ← `uz.railtech.crm.cabinet.message_sent.v1`
(ответ менеджера в ленту кабинета) и `uz.railtech.crm.lead.erased.v1` (стирание ленты); `eds` — §10.2.
`platform-bff` (B5) ← `uz.railtech.erp.*.v1`, `uz.railtech.crm.lead.*.v1`, `uz.railtech.identity.user.*.v1` и с волны 12
`uz.railtech.eds.*.v1` (с D1-6 — подсказки `queue`, `counters`, `notifications`): BFF Платформы
превращает события в подсказки инвалидации SSE (`GET /api/v1/events/stream`, `platform-bff.yaml` 0.5.0), данных событий не
хранит; приёмник `http://platform-bff:8000/bus/v1/events` виден только внутри сети compose (Caddy `/bus/*` на домене
Платформы отдаёт 404); секреты пар — `RT_BUS_SECRET_ERP_PLATFORM_BFF`, `RT_BUS_SECRET_CRM_PLATFORM_BFF`, с волны 12
`RT_BUS_SECRET_EDS_PLATFORM_BFF` (только окружение).
Тест проверяет: маска совпадает хотя бы с одним типом, подписчик не подписан на свои события.

### 9.6. Совместимость (L8) и генерация (L6)

В пределах `vN` — только новые необязательные поля (в `properties`), новые типы (файлы) и новые определения `$defs`;
аннотации (`title`, `description`, `examples`, `x-*`) не сравниваются. Всё прочее — ломающее, в обе стороны:

- сужение: удаление или переименование поля, новое обязательное поле, сужение enum/const/`type`/`format`/`pattern`/
  границ, ужесточение `additionalProperties`, новые условия `allOf`/`if`/`not`, удаление файла типа или определения;
- расширение: новое значение enum или смена const, снятый `required`, расширенный `type` (в т. ч. `null`), ослабленные
  или снятые `minimum`/`maximum`/`minLength`/`maxLength`/`pattern`/`format`, новая ветка `oneOf`/`anyOf`, ослабленный
  `additionalProperties` — приёмник терпим только к лишним полям (L10), старый подписчик ответит 422 → `dead`.

Ломающее — только новым файлом `v(N+1)` с двойной публикацией на переходе.

`scripts/events_compat.py` сравнивает каждую схему `events/**` (кроме примеров) и `bus/subscriptions.schema.json` с
базой `CONTRACTS_BASE_REF` (по умолчанию `origin/main`; `git show <ref>:<путь>`, `$ref` разворачиваются в обеих
версиях); файла в базе нет — новое. Обхода нет: красный `make contracts` — значит нужен `v(N+1)`.

Модели — один генератор (`datamodel-code-generator`, Pydantic v2) → пакет `rt-contracts` в
`packages/contracts/generated/python` (`from rt_contracts.events import TYPES, Envelope`), ставится по пути. `rt-bus`
от него не зависит: проверяет `data` по JSON Schema из каталога `RT_BUS_CONTRACTS_DIR` (= `packages/contracts/events`).

### 9.7. ERP на шине (B3)

**Публикация.** События публикует сервисный слой ERP (`integration/services/events.py`, `document_events.py`) в той же
`transaction.atomic()`, что и изменение: откат транзакции — события нет; ошибка публикации (шина, кэш секрета, `data` не по
схеме типа) — исключение наружу и откат изменения; `except Exception` вокруг публикации нет (тест `test_bus_publish.py`).
Сигналов Django для событий нет. Где какое событие рождается:

| События | Сервис |
|---|---|
| `request.created` | заявка из Cabinet (`portal/services/requests.py`, `source=cabinet`), передача клиента из CRM (`integration/services/handoff.py` и инструмент `create_request` `erp-mcp`, `source=crm`), сделка сотрудника (`register_new_deal`, `source=erp`) |
| `deal.stage_changed`, `deal.lost` | `transition_deal_stage` (смена стадии FSM; стадию контракта даёт `stages.py`) |
| `deal.won` | `projects.log_project_done_once` (один раз, когда проект выполнен И стадия `CLOSED_WON`: с оплаты, акта, скана, отмены счёта или акта либо с перехода в `CLOSED_WON`; не при подписании договора) |
| `quote.sent`, `quote.viewed`, `quote.accepted`, `quote.rejected`, `quote.acceptance_code_requested` | отправка КП, просмотр публичной страницы, акцепт и отказ (`lifecycle_accept`, принудительное одобрение), код акцепта для Telegram (`portal/services/acceptance.py`) |
| `contract.signed` | прикрепление скана (`contract_flow.apply_transition`, `by=both`); `sign_contract_by_client` его больше не публикует (согласие клиента — `contract.status_changed`) |
| `invoice.issued`, `invoice.paid`, `invoice.overdue` | `issue_invoice`, `record_payment`, ежедневное напоминание об оплате (`send_payment_reminders`: одно `invoice.overdue` на просроченный счёт — статуса «просрочен» нет) |
| `invoice.cancelled`, `act.cancelled` | `cancel_invoice` (кроме черновика), `cancel_act` (только акт, о котором шина уже знает: был `act.issued` или `act.returned`) |
| `act.issued`, `act.accepted`, `act.returned` | первая отправка акта из окна «Отправка» (`act_sending.send_act`; принятый или возвращённый без отправки, записанный сотрудником, — вместе с `act.accepted` / `act.returned`), `sign_act`, `reject_act` (клиент неотправленный акт вернуть не может) |
| `delivery.status_changed`, `delivery.eta_changed` | `ensure_fulfillment` (создание исполнения), `update_fulfillment_status` |
| `delivery.line_accepted`, `delivery.line_disputed` | `accept_delivery_line`, `dispute_delivery_line` |
| `document.created` | переход «не выпущен → выпущен» у КП, договора, счёта, акта, накладной, `GeneratedDocument` (правило `portal.services.documents.is_issued`) |
| `invite.sent` | `invite_contact_to_portal` (за ушедшее письмо) |
| `invite.requested` | `invite_contact_to_portal` (канал `telegram`: ERP в Telegram не пишет, событие уходит только контакту с `telegram_user_id` и сопоставлением с контактом CRM) |
| `mail.requested` | любое письмо ERP (W18A-P1): `notifications.emails.send_templated_email` → Django `EmailBackend` `notifications.bus_backend.BusEmailBackend` → `notifications/mail_bus.py` (§9.9); `send_mail` тоже идёт этим путём, SMTP в ERP нет |

Компания без `CrmClientMapping` событий не порождает. `correlationid` по умолчанию — `X-Request-ID` входящего запроса
(`RequestIDMiddleware` принимает только безопасную строку `A-Za-z0-9._-` до 128 знаков, иначе новый UUID), вне запроса
(Celery) — новый UUID. Код акцепта: в outbox маска `***`, значение — кэш Redis на 20 минут (`DjangoCacheStash`; в ERP запись идёт fail-closed — `integration.bus.FailClosedCacheStash`: кэш недоступен при публикации — `CacheUnavailable`, публикация и изменение откатываются, S0-2) до доставки;
истёк — доставка `dead` с `SECRET_EXPIRED`, клиент запрашивает код заново.

**Приёмник.** `POST /bus/v1/events` в `erp-backend` (JWT и сессия не нужны — подпись §9.3). Только внутри сети compose:
Caddy отдаёт `/bus` и `/bus/*` на ERP-домене 404, другие домены до `erp-backend` не доводят. Неверный `endpoint` у издателя
(404/410) уходит в `dead` сразу — runbook `docs/runbooks/rt-bus-erp.md`.

**Подписки ERP (L13).** `uz.railtech.crm.client.updated.v1`, `uz.railtech.crm.contact.{created,updated,deleted}.v1` —
проекции (`integration/services/crm_projections.py`, состояние применённых снимков — `CrmProjectionState`). ERP обновляет
только поля, которыми владеет CRM (ADR-0015 п. 5, ORCHESTRATOR §3 п. 16): название и ИНН компании (`Company.name`, `Company.inn`;
ИНН, занятый другой компанией ERP, не применяется — запись в журнал) и данные контакта (ФИО, должность, телефон, e-mail,
Telegram, язык, канал, признак основного); сегмент, `is_active` и ответственный полей в ERP не имеют. Финансы, прочие
реквизиты (адрес, банк, МФО — в схеме `client.*.v1` их нет) и права контакта в Cabinet (`can_act`) снимок не трогает; контакт,
созданный по событию, получает `can_act=false`. **В ERP название и ИНН компании, связанной с CRM, только для чтения:** API ERP
отклоняет их правку — internal `PATCH /accounts/companies/{id}/` 400, portal `PUT /company` 422, код
`REQUISITES_MANAGED_BY_CRM` (контракт портала 0.3.1; несвязанная компания правится как раньше). Снимок старее применённого
(`updated_at`; `deleted_at` у удаления) не применяется; `contact.deleted` **архивирует** контакт (`Contact.archived_at`, не
удаляет: каскад стёр бы коды акцепта КП — след): `can_act=false`, Telegram отвязан, сессии портала и ссылки входа сняты, вход и
приглашение закрыты, запись и связи остаются; более новый снимок возвращает контакт из архива (права — заново). Контакт,
переехавший к другому клиенту CRM, переносится в компанию нового клиента, если она известна ERP, иначе остаётся с записью в
журнал. Неизвестный клиент (нет `CrmClientMapping`) — пропуск с записью в журнал, не ошибка.

### 9.8. CRM на шине (B4)

**Публикация.** CRM — издатель `rt://crm`; события публикуются из сервисного слоя (`app/bus/events.py`) в транзакции изменения:
строка outbox пишется тем же `COMMIT`, что и данные; откат — события нет; вне транзакции и при ошибке схемы публикация бросает
исключение и изменение откатывается (никакого «сообщить потом»). Раскладку по подписчикам и доставку делает периодическая
задача `rt_bus.pump` (Procrastinate: сразу после коммита транзакции с публикацией и каждые 5 с как страховка).

| Тип | Когда публикуется (сервис) |
|---|---|
| `crm.client.created.v1` | клиент создан вручную, «Сделать клиентом» с новым клиентом (`ClientService`) |
| `crm.client.updated.v1` | изменены название, ИНН, сегмент, ответственный, активность; передача записала `erp_company_id` (`ClientService`, `ErpHandoffService`, обработчик событий ERP) |
| `crm.contact.created.v1` / `updated.v1` / `deleted.v1` | `ClientContactService` (в т. ч. `updated` для контактов, потерявших признак основного); основной контакт, созданный передачей в бэк-офис (`ErpHandoffService`); `deleted_at` — время базы |
| `crm.lead.created.v1` | лид из бота, формы сайта, «Новый лид» вручную |
| `crm.lead.stage_changed.v1` | любой переход стадии (`stages.transition`: менеджер, квалификатор, таймеры, склейка лидов); `reason` — только код из справочника CRM (`app/bus/reasons.py`), свободный текст остаётся в CRM |
| `crm.lead.updated.v1` | смена ответственного (в т. ч. массовая передача дел уходящего сотрудника — событие на каждый лид и клиента), привязка к клиенту, изменение `score`, заявка ERP (`erp_request_id`); новая передача от бота (`escalation.apply`, `changed_fields = ["handoff"]`, D1-1) |
| `crm.lead.message_added.v1` | каждое сообщение переписки — входящее от лида и исходящее от бота и менеджера (`app/services/message_log.py`, та же транзакция, что и строка `messages`; D1-1). Заметки команды — не сообщения переписки, не публикуются |
| `crm.lead.erased.v1` | лид обезличен по `/delete` бота (без данных, только идентификаторы) |
| `crm.lead.merged.v1` | склейка Telegram-лида и лида с тем же телефоном |
| `identity.user.created.v1` / `updated.v1` / `deactivated.v1` | `UserService`: создание, смена имени, должности, языка, ролей Платформы и доступа, отключение; первый администратор; смена имени при входе по SSO (`SsoService`) |
| `crm.mail.sent.v1` / `crm.mail.failed.v1` | итог письма, запрошенного ERP или EDS с `notify` (W18A-P1): `MailService` в транзакции смены статуса строки `email_log` (`app/bus/events.py::mail_result`), §9.9 |

Диалоги песочницы (`source = sandbox`) на шину не уходят. Контактов лида и переписки в событиях нет. `correlationid` — `X-Request-ID`
запроса (middleware `BusCorrelationMiddleware` после `CorrelationIdMiddleware`), для задач очереди — новый UUID; `traceparent` —
из заголовка запроса. Передача клиента в бэк-офис (`POST /clients/handoff`) остаётся REST (§2): синхронный вызов с ответом.

**Приёмник и обработчики.** События ERP (`erp_types()`: все `uz.railtech.erp.*.v1`, кроме кода акцепта и типов для EDS —
`NOT_FOR_CRM`, сейчас `quote.ready_for_approval`) — `ErpEventsService.apply` в транзакции inbox: зеркало
сделки (порядок по `time`), индекс документов, лента лида, служебные уведомления; сообщения Telegram записываются в
`erp_event_notices` и уходят после коммита (задача после обработки, сборщик раз в минуту, не позже суток; ушедшим адресатам
повторно не шлются). Клиента нет или `erp_company_id` не совпадает — ошибка обработки (повтор, затем `failed`).
`quote.acceptance_code_requested` — inline-обработчик: код доставляется в Telegram контакту из памяти запроса, в inbox лежит маска.
`invite.requested` — тоже inline (D1-9): бот присылает приглашение сразу, итог (отправлено или причина словами) пишется в `client_notices`
и виден менеджеру в карточке клиента и лида; секретов в событии нет. «Заявка принята» (`request.created`, `source` `crm` или `cabinet`) идёт
обычным путём через `erp_event_notices`: бот, а клиенту без Telegram — письмо; повторная доставка события второго сообщения не даёт.

**Секрет пары `erp ↔ crm`** (L12): `RT_BUS_SECRET_ERP_CRM` / `RT_BUS_SECRET_CRM_ERP`, если заданы; иначе
`hex(HMAC-SHA256(webhook_secret, "rt-bus/v1/<издатель>-><подписчик>"))` из каждого действующего секрета вебхуков сопряжения
(текущего и предыдущего, «Подключения» → ERP); перечитывается при каждом приёме и доставке, поэтому смена и ротация действуют
без перезапуска. Прочие подписчики — только окружение. Эксплуатация (журнал, DLQ, повтор, метрики) — runbook `docs/runbooks/rt-bus-crm.md`.

### 9.9. Почта: один отправитель (W18A-P1, B-INB-6)

Исходящую почту ансамбля отправляет **только почтовый сервис CRM** — через SMTP карточки «Почта» Платформы («Подключения →
Почта»: пароль только на запись, последние символы, «Проверить связь», «Проверить отправку» с итогом словами, смена — в журнале
аудита `integrations.smtp`). ERP и EDS SMTP не знают; переменных `EMAIL_*` у ERP нет. Решения владельца 2026-10-28 («почта —
один канал на вход и выход», «настройка интеграций только через интерфейс», «рассылки — только с основного домена»; рассылок
пока нет — B-MKT-1).

**Запрос.** Система-владелец шаблона рендерит тему, текст и HTML сама и публикует `uz.railtech.<домен>.mail.requested.v1` в
транзакции своего изменения (outbox; откат — письма нет). Схема `data` у ERP и EDS одна (тест `test_mail_request_is_the_same_for_erp_and_eds`):

| Поле | Что |
|---|---|
| `request_key` | ключ идемпотентности отправителя (`^[A-Za-z0-9._:/-]{1,128}$`): одно письмо на (`source`, ключ) — UNIQUE в `email_log`; ERP — `erp:email_log:<id>`, EDS — `eds:<объект>:<id>` |
| `purpose` | назначение — код шаблона отправителя (`quote_sent`, `portal_magic_link`…); видно в журнале доставки словами |
| `to`, `reply_to?`, `subject`, `language?` | до 10 адресов, одно письмо всем; тема без секретов (видна в журнале) |
| `ref?`, `notify?` | объект отправителя (`{kind, id}`) и нужен ли итог; итог несёт тот же `ref` |
| `attachments?` | метаданные вложений: `filename`, `content_type`, `size` (≤ 20 МиБ), `sha256` |
| `content` | `{alg: "fernet-pair-v1", ciphertext}` — JSON `{text, html, links: [{url, expires_at}]}` шифртекстом |

**Тело шифруется ключом пары.** Ключ Fernet = `urlsafe_b64(HMAC-SHA256(секрет пары «<домен> → crm», "rt-mail/v1/content"))`:
секрет пары обе стороны уже знают (он подписывает доставку, §9.3; для ERP ↔ CRM выводится из секрета вебхуков сопряжения, L12;
EDS → CRM — `RT_BUS_SECRET_EDS_CRM`), шифрует первый, CRM пробует каждый действующий. Поэтому ссылки входа в кабинет, приглашения
и ссылки на вложения не лежат открыто ни в outbox отправителя, ни в inbox CRM, ни в их бэкапах. Открыть не удалось — итог
`failed` `content_unreadable`. Тест-вектор формата — в тестах CRM, ERP и EDS. Почему не `stash` (§9.2): он живёт 20 минут в
Redis отправителя — простой CRM дольше терял бы письмо, а у EDS Redis нет.

**Вложения — по ссылке на объект хранилища отправителя**, не байтами по шине. Ключи S3 у каждого сервиса свои (S0-9), чужих
бакетов CRM не видит: отправитель кладёт файл в своё хранилище (ERP — `erp-temp/mail/<uuid>/…`, правило удаления 1 сутки; EDS —
`eds-private`, `ObjectStorage.presign`) и передаёт подписанную ссылку S3 на чтение **одного** объекта со сроком (ERP — 24 ч) —
только внутри шифртекста. Почтовый воркер CRM скачивает файл перед отправкой (не в пути пользователя): только с хранилища
ансамбля (`S3_ENDPOINT`, без перенаправлений), с пределом размера, сверяет размер и sha256 (`app/integrations/mail_attachments.py`).
Ссылка истекла или объект удалён (403/404/410) — итог `failed` `attachment_unavailable`; 5xx и сеть — повтор.

**CRM.** Обработчик (`app/services/mail_requests.py`, в транзакции inbox) пишет строку журнала доставки `email_log` (`source`
`erp`/`eds`, `purpose`, `request_key`, `ref`, `notify`; тело, HTML и ссылки — шифртекстом `SECRETS_KEY`, стираются после
итога); повтор с тем же ключом — без второй строки (проверка + UNIQUE и точка сохранения: два воркера одновременно — одна
строка, тест с барьером). Почта не настроена — сразу `skipped_no_smtp` и `failed` `smtp_not_configured` (решение архитектора 2026-10-28: ждать настройки письмо не должно; в журнале доставки причина словами «Почта не настроена — Настройки · Подключения · Почта»). Для пилота сопряжение ERP с CRM обязательно (без него у ERP нет секрета пары — `MAIL_PAIR_SECRET_MISSING`, runbook `deploy.md`, «Первый вход»). Постановка в очередь —
после коммита (хук `after_processed`), потерянную подбирает сборщик раз в 2 минуты; задача на строку одна (`queueing_lock`) и не
идёт параллельно (`lock`). Временная ошибка SMTP (сеть, TLS, вход, ответ 4xx) — строка остаётся `queued` с причиной и
повторяется (3 попытки); постоянная (5xx на адрес, отправителя или данные) или последняя попытка — `failed` с причиной.
Выключатель «Почта» центра внешних сервисов держит письма всех систем в очереди.

**Итог.** При `notify` CRM публикует `uz.railtech.crm.mail.sent.v1` / `mail.failed.v1` в транзакции смены статуса (без текста
и адресов; адреса в `detail` заменены на `<адрес>`). ERP (`integration/bus_handlers.py` → `notifications/mail_bus.apply_mail_result`)
применяет только `requester = erp`: журнал писем ERP (`EmailLog` `QUEUED` → `SENT`/`FAILED`), для `ref.kind = quote` — журнал КП
(`quote.email_sent` / `quote.email_failed`) и `Quote.send_report` (почта из `sent_via` в `skipped` с `EMAIL_DELIVERY_FAILED`).
Повтор итога идемпотентен; «ошибка» после «отправлено» не применяется.

**Строка здоровья «Почта» — одна на ансамбль** (сервис `mail` реестра CRM); `erp.mail` из реестра и из `/health` ERP убран (код в
enum `ExternalServiceCode` контракта ERP остаётся — читатель пропускает неизвестные, выключатель `PUT /externals/mail/switch`
принимается и ни на что не влияет). Журнал доставки — `GET /api/v1/integrations/smtp/log` CRM (поля `source`, `purpose`,
`attachments`) → BFF `listMailLog` → карточка «Почта».

## 10. EDS (волна 12, этап C1)

ADR-0015 (EDS — отдельный сервис, владелец реестра и маршрутов согласования), runbook
[`wave12-eds-c1.md`](../history/runbooks/wave12-eds-c1.md) §2 (нормативка), карта интеграции §7 (EDS-01, EDS-02, EDS-03). Источник
истины — файлы `packages/contracts/`; здесь — объяснение.

| Файл | Что | Версия |
|---|---|---|
| `openapi/eds.yaml` | API EDS `/api/v1` для BFF Платформы: обмен токена, `/me`, письма и резолюции, документы, маршруты согласования, реестр и экспорт, файлы с версиями; `/health` | 0.2.0 |
| `events/eds/*.v1.json` (+ `_defs.v1.json`, `examples/`) | 16 типов `uz.railtech.eds.*.v1` (8 — §10.2, `mail.requested` — §9.9, `notice.requested` — P8b, `signing_authority.expiring` — SIGN-2, `document.notice_requested` — СЦ-9, `signing.visas_changed` — Х-1, `document.notice_resolved` — КОЛОКОЛ-1, `import.registered` — ИМП-1а) | v1 |
| `events/erp/quote.ready_for_approval.v1.json` | КП готово к одобрению (определения — `QuoteReadyForApproval`, `QuoteVisa` в `erp/_defs.v1.json`) | v1 |
| `events/identity/_defs.v1.json` | `User.permissions.eds` — необязательное, аддитивно в v1; `User.permissions.sections` — разделы модулей EDS и ERP и уровень (`full`/`read`), необязательное, аддитивно в v1 (D1-8: зона исполнителя резолюции в EDS, `assignee_zone_mismatch`) | v1 |
| `bus/subscriptions.yaml` | подписчик `eds`; новые типы `erp` и `platform-bff`; `crm` без `quote.ready_for_approval` | — |
| `platform-rbac.yaml` (+ схема) | `backend.eds` разделов EDS → коды прав EDS | каталог v2 |

### 10.1. API (`eds.yaml`)

- **Кто зовёт.** Только BFF во внутренней сети (`http://eds-api:8000`); внешнего маршрута в Caddy нет, своей формы входа нет.
- **Пути.** `/api/v1/letters` (список, регистрация), `/letters/{letter_id}` (карточка), `…/resolution` `{text, assignees[{crm_user_id,
  zone}], due, min_margin_pct}`, `…/return` `{comment}`, `…/reject` `{reason}`, `…/submit` (повторная подача возвращённого); `/documents` (типы `memo`, `application`, `report`,
  `letter_out`; поля `ServiceMemo` SPEC-v3 §10.4), `/documents/{document_id}`, `…/submit`; `/approvals?mine=1`,
  `/approvals/{approval_id}` (шаги маршрута, чек-лист и снимок КП для показа), `…/decision` `{decision: approve|return|reject,
  comment, channels?}` — `comment` обязателен для `return` и `reject`; `/registry` (фильтры «Все документы» SPEC-v3 §7.3: тип,
  статус, период, ответственный, клиент, номер, поиск; **не шире прав на вид документа** — письма только с `letters.read`, чужие черновики скрыты, D1-10), `/registry/export` (xlsx, csv; те же правила видимости); `/files` (multipart, `version_of` — новая
  версия), `/files/{file_id}` (поток), `/files/{file_id}/versions`.
- **Идентификатор в пути — UUID объекта, не номер** (решение E1, принято лидом; для архитектора — уточнить формулировку runbook
  §2.3 `/letters/{no}`): номер реестра содержит `/`, `%2F` в пути прокси и фреймворки декодируют по-разному. Номер — поле объекта
  и фильтр `GET /api/v1/registry?number=ВХ-104/26`.
- **Входящее письмо.** Регистрация сразу даёт `awaiting_resolution` (`letter.registered`); резолюция → `resolved`, отказ →
  `rejected` (конечные); возврат → `returned`: письмо у регистратора (`letters.register`), повторная подача `POST …/submit` →
  снова `awaiting_resolution`, номер прежний. Таблица переходов — `info.description` файла.
- **Служебная записка, заявление, отчёт.** `draft` → `submit` → `on_approval`; директор `approve`: без суммы → `approved`, с суммой
  → `to_accountant`, затем бухгалтер (`payments.confirm`) `approve` → `paid`; `return` → `returned` (автор правит, новая версия,
  новый круг); `reject` → `rejected`. Исходящее письмо: `draft` → `submit` → `sent` (ИСХ). Таблица — `DocumentStatus`.
- **Архив без операции.** `document.archived` EDS публикует сама, когда маршрут документа завершён окончательно (одобрен на
  последнем шаге — `approved`/`paid` — или отклонён) и при отправке исходящего письма; документ сохраняет итоговый статус и
  получает `archived_at`.
- **Чек-лист КП** сверяет маржу с порогом **резолюции EDS** (владелец поля — EDS); `min_margin_pct` в
  `erp.quote.ready_for_approval` — снимок для показа. Снимок КП в `Approval.quote` повторяет `QuoteReadyForApproval` события.
  Строки визы и маржи — **блокирующие** (`ChecklistItem.blocking = true`): красная → `approve` 409 `checklist_not_green`.
  Строка «срок» — **предупреждение** (`blocking = false`, решение архитектора 2026-10-26, C1-G-1): КП, готовое позже срока
  резолюции, директор одобряет, осознанно приняв опоздание; маршрут получает `Approval.approved_late = true`, журнал —
  строку `approval.approved_late`, событие `approval.decided` — `approved_late: true`. Срок резолюции раньше сегодняшней
  даты (`Asia/Tashkent`) — 422 (`details.fields.due`). С 0.2.0 (аддитивно).
- **Отправитель письма** (`IncomingLetterSender`, 0.2.0): `LetterSender` (название, ИНН) и контактное лицо (`contact`);
  письмо по заявке ERP берёт их из `erp.request.created` (`payload.company_name`, `company_inn`, `contact_name`), менеджера —
  из `payload.manager_crm_user_id` (C1-G-7). Адресат исходящего письма и клиент в реестре — `LetterSender`, как раньше.
- **Номера** (§2.1 runbook): `<обозначение>-NNN/ГГ` — входящее и исходящее (одобрение КП, отправка письма),
  `<обозначение>-ГГГГ/NNN` — служебная записка, заявление, отчёт. Обозначения задаёт владелец («Настройки · Нумерация», задача «Н»;
  пишет ERP, EDS держит копию — `GET /numbering-labels`, SET-01): по умолчанию `IN`, `OUT`, `MEMO`, `APP`, `REP`; выданные раньше — `ВХ`, `ИСХ`, `СЗ`, `ЗЯ`, `ОТ`;
  счётчик на тип и год (`Asia/Tashkent`) под `SELECT … FOR UPDATE`, без пропусков; номер не возвращается. ЗВ/ПР/КП/ДОГ/СЧ/АКТ —
  у ERP, EDS хранит ссылки (`ErpLinks`).
- **Ошибки** — `Error {code, message, source: "eds", details}`, как у BFF (§8); коды — в `info.description` файла.
- **Пагинация** — `cursor` + `limit` (1–100), ответ `{items, next_cursor}`. Это действующая форма; целевая — две формы
  списка [стандарта данных](data-standard.md) (DS-7 «Форма списка»): реестры документов переходят на страницу с итогом
  срезами программы WORK-SCREENS, ленты остаются на курсоре.
- **Право на каждую операцию** — расширение `x-rt-permissions`: список кодов EDS, любого из которых достаточно (пустой — любой
  активный сотрудник проекции, только `/me`). Публичны только `/health` и обмен токена. Тест контракта
  (`tests/test_platform_rbac.py`) проверяет, что расширение есть у каждой защищённой операции; сервис сверяет с ним свою
  таблицу маршрутов.

### 10.2. События и подписки

**v2 с 2026-11-13 (задача «Н»).** Десять типов с номером реестра — `letter.registered|resolved|returned|rejected`,
`document.registered|archived|signed`, `approval.requested|decided`, `notice.requested` — EDS публикует как `.v2`: данные
те же, шаблон номера принимает любое обозначение из настроек (`_defs.v2.json`). Шаблон v1 знал только ВХ, ИСХ, СЗ, ЗЯ, ОТ,
а ослабить его в v1 нельзя (L8). Подписчики (ERP, CRM, BFF) принимают v1 и v2 одним обработчиком; v1 этих типов EDS больше
не публикует, они остаются в контракте на переходный срок (§7).

| Тип | Когда | Подписчики v1 |
|---|---|---|
| `uz.railtech.eds.letter.registered.v1` | письмо получило ВХ-номер: вручную или по `erp.request.created`; `source.crm_inbound_mail_id` — ВХ из очереди «Входящая почта» (W18A-P2) | platform-bff, crm (письма с `source`); erp — v2, квитанция о регистрации письма компании в кабинете (ЛИД-8, ADR-0026) |
| `uz.railtech.eds.letter.resolved.v1` | резолюция: исполнители (`crm_user_id`, `zone`: `goods`, `services`, `payment_terms`), срок, `min_margin_pct`, `links` (`erp_request_id`, `erp_deal_id`, `deal_number`) | erp (задание расчёта, стадия `CALCULATION` — FSM ERP `CALCULATING`; §10.6), platform-bff |
| `uz.railtech.eds.letter.returned.v1` | возврат регистратору с комментарием (повторная подача — `POST …/submit`, без события) | platform-bff |
| `uz.railtech.eds.letter.rejected.v1` | отказ с причиной | erp (сделка → `LOST` с причиной), platform-bff |
| `uz.railtech.eds.document.registered.v1` | номер документа (СЗ, ЗЯ, ОТ — при создании; ИСХ — при отправке письма); у ИСХ с 2026-11-16 — необязательный `document.letter`: получатель (название, ИНН, почта) и «в ответ на» (ВХ) | platform-bff; erp — v2, «Письма» в кабинете компании-получателя (ЛИД-8, ADR-0026) |
| `uz.railtech.eds.document.archived.v1` | автоматически: маршрут документа завершён окончательно (одобрен на последнем шаге или отклонён), исходящее письмо отправлено | platform-bff |
| `uz.railtech.eds.approval.requested.v1` | шаг стал текущим: маршрут (круг) открыт — первый шаг; решение передало маршрут дальше — следующий шаг (`step.index`); кто решает | platform-bff |
| `uz.railtech.eds.approval.decided.v1` | решение на шаге: `decision`, `comment`, `route_status`, для одобренного КП — `outgoing_number` (ИСХ), `channels` и `approved_late` (одобрено с опозданием; необязательное, с 2026-10-26) | erp (EDS-03 для `object.kind = quote` и закрытого маршрута), platform-bff |
| `uz.railtech.eds.mail.requested.v1` (W18A-P1) | EDS просит почтовый сервис CRM отправить письмо (`app/services/mail_out.py::request_mail`; первый вызов — письмо на бланке, P4) — §9.9 | crm (platform-bff — без подсказки) |
| `uz.railtech.eds.notice.requested.v1` (P8b) | уведомление сотрудникам по поручениям входящих: поручение выдано, напоминание о сроке, «Просрочено», перенос запрошен и решён, «Ознакомиться», письмо исполнено; CRM — колокольчик (`staff_notifications`) и Telegram (`app/services/eds_notices.py`) | crm, platform-bff (подсказка) |

ERP публикует `uz.railtech.erp.quote.ready_for_approval.v1` (EDS-03) — EDS открывает маршрут «КП» с чек-листом. Подписка `eds` ←
`uz.railtech.identity.user.*.v1` (проекция сотрудников с `permissions.eds`), `uz.railtech.erp.request.created.v1` (письмо по
заявке; отправитель и менеджер — необязательные поля `payload` с 2026-10-26, C1-G-7: `company_name`, `company_inn`,
`contact_name`, `manager_crm_user_id`; ERP берёт менеджера из ответственного передачи CRM, иначе из ответственного сделки с
сопоставлением CRM), `uz.railtech.erp.quote.ready_for_approval.v1`. Объект маршрута для ERP — `approval.object` (`erp_quote_id`,
`quote_version`, `erp_deal_id`): решение применяется к той версии КП, для которой открыт маршрут. Секреты пар (только окружение):
`RT_BUS_SECRET_CRM_EDS`, `RT_BUS_SECRET_ERP_EDS`, `RT_BUS_SECRET_EDS_ERP`, `RT_BUS_SECRET_EDS_PLATFORM_BFF`, с W18A-P1 —
`RT_BUS_SECRET_EDS_CRM` (запрос письма, им же шифруется тело — §9.9).

ERP применяет события EDS (E5) — §10.6.

### 10.3. Вход и права

Сотрудник — только через BFF: CRM выдаёт токен сотрудника `aud = eds` (`POST /api/v1/auth/sso/token {"aud": "eds"}`, только
активному с непустым `permissions.eds`, иначе 403 `eds_access_denied`), EDS обменивает его на свой токен доступа
(`iss = eds`, `aud = eds-api`, 15 минут, без refresh) — `sso-token.md`, «Токен сотрудника для EDS» (решение лида L-C1-1).
Обмен проверяет `iss = crm` и `aud = eds`; API принимает только `aud = eds-api`. Право проверяется по проекции сотрудников на
момент запроса; отзыв действует сразу. Нет поля `permissions` (или `permissions.eds`) в снимке сотрудника — доступа к EDS нет
(CRM до задачи E4 публикует снимок без поля).

### 10.4. Права EDS из каталога ролей

Коды v1 (`EdsPermission`): `letters.read`, `letters.register`, `letters.resolve`, `memos.create`, `memos.approve`,
`approvals.decide`, `registry.read`, `registry.export`, `payments.confirm` (решение архитектора: шаг «бухгалтер» служебной
записки с суммой), с eds.yaml 0.3.0 `bus.manage` — журнал шины EDS в Admin · Журнал интеграций (W13-A2),
`files.upload` (D1-2b) — загрузить свой файл и читать только свои файлы (письмо на имя директора к «Создать заявку», D1-2b). Перечень — в `eds.yaml` и схеме каталога; в событиях шины (`identity`, `eds`) код — строка по шаблону
`^[a-z_]+\.[a-z_]+$`, не перечень, поэтому новый код не ломает события v1. CRM вычисляет их из ролей Платформы так же, как права ERP (объединение по
разделам; `full` включает `read`), и публикует в `identity.user.*` как `user.permissions.eds`. Отображение (`platform-rbac.yaml`,
`backend.eds`):

| Раздел | `read` | `full` |
|---|---|---|
| `eds.inbox` | `letters.read`, `registry.read` | + `letters.resolve` (резолюция; регистрация с P8 — отдельный раздел) |
| `eds.inbox.register` (только `full`, P8) | — | `letters.read`, `registry.read`, `letters.register` (регистрация входящих и исходящих писем без резолюции) |
| `eds.drafts` | — | `approvals.decide` |
| `eds.projects` | `registry.read` | `registry.read` |
| `eds.payments` | `registry.read` | `registry.read`, `registry.export` (ERP `data.export` этого раздела), `payments.confirm` |
| `eds.memo.create` | — | `memos.create` |
| `eds.memo.approve` | — | `memos.approve` |
| `admin` | — | `bus.manage` (журнал шины, W13-A2) |
| `crm.clients` | — | `files.upload` (свой файл — письмо директору к «Создать заявку»; чужой файл — 404, документов и реестра не открывает; D1-2b) |

Итог по ролям (тест `packages/contracts/tests/test_platform_rbac.py`): «Директор» — все коды документов и `files.upload` (без
`bus.manage`: у директора `admin` — только чтение); «Менеджер» — `letters.read`,
`registry.read`, `memos.create`, `files.upload`; «Делопроизводитель» (P8) — `letters.read`, `letters.register`, `registry.read`,
`memos.create`; «Менеджер-универсал» (P8) — коды «Бухгалтера» и `files.upload`; «Снабженец», «Гл. инженер» — `registry.read`, `memos.create`; «Бухгалтер» — `letters.read`,
`registry.read`, `registry.export`, `payments.confirm`, `memos.create`; «Менеджер и бухгалтер» гейта R-3 (лиды и «Счета и
оплаты» — полный доступ) — `registry.read`, `registry.export`, `payments.confirm`; «Администратор» — `memos.create` (свои
служебные записки; писем, реестра и маршрутов не видит — R3-D-2; допустимо, решено архитектором) и `bus.manage` (метаданные
доставок шины без тел событий). Шаг «бухгалтер» маршрута
служебной записки с суммой решает любой с `payments.confirm` (решение архитектора; `registry.export` для этого не используется).

### 10.5. Версии

`eds.yaml` до 1.0 растёт минорными версиями (§7.1); события — правила §9.6 (`v(N+1)` для ломающего). Поле
`identity.User.permissions` и тип `erp.quote.ready_for_approval.v1` — аддитивные изменения v1. Коды прав в событиях — шаблон,
а не перечень: новый код EDS — не новая версия событий.

### 10.6. ERP ↔ EDS (E5): как ERP применяет события и когда публикует КП

- **`eds.letter.resolved` (EDS-01).** Сделка — `links.erp_deal_id`, иначе `links.erp_request_id` (заявка ERP и есть сделка).
  ERP заводит задание расчёта (`CalcTask`, одно на `eds_letter_id`; новая резолюция того же письма его обновляет):
  исполнители (`crm_user_id` → пользователь ERP через `CrmUserMapping`, зона `goods`/`services`/`payment_terms`), срок,
  `min_margin_pct` — проекция резолюции, владелец полей — EDS. Сделка переходит в FSM `CALCULATING` (`quoting` контракта)
  обычным переходом (из `DRAFT` — через `SOURCING`, как отправка КП), событие `deal.stage_changed` — в той же транзакции.
  Неизвестный сотрудник — исполнитель без пользователя и запись WARNING в журнале сделки; нет ссылки или сделки — пропуск с
  записью в журнал; сделка дальше расчёта (КП отправлено, договор) — стадия не меняется, запись в журнал.
  Резолюция не переоткрывает закрытую сделку (`CLOSED_LOST`, `CLOSED_WON`) — WARNING в журнал. События не по порядку: более
  старая резолюция (`resolution.decided_at` раньше действующей) после новой не применяется — WARNING в журнал.
- **`eds.letter.rejected`.** Сделка → `CLOSED_LOST` с причиной (`deal.lost` несёт `lost_reason` из события) — только до
  отправки КП клиенту (FSM до `CALCULATING` включительно); позже (КП у клиента, договор, сделка выиграна) — WARNING в журнал,
  сделка не закрывается. Уже проиграна — без изменений.
- **Визы КП в ERP** (решение лида по ревью E5, Б1): шаги виз строятся из исполнителей задания расчёта в зонах `goods` и
  `services`, у которых есть пользователь ERP (исполнитель, заведённый позже резолюции, привязывается при отправке по
  `CrmUserMapping`); визирует назначенный исполнитель шага — право `quote.review` для визы не нужно. Директор и прочие
  держатели `quote.review` шагов виз в ERP не получают — одобрение директора только в EDS. Автор КП, если он исполнитель
  зоны, визирует её самой отправкой. КП без задания расчёта виз не ждёт (`required_zones` пусто). Визирует исполнитель с
  действующим членством в компании-владельце КП; зона резолюции, которую визировать некому (исполнитель не заведён в ERP или
  не в компании), блокирует отправку на согласование — 409 `VISA_ASSIGNEE_NOT_IN_ERP` (в EDS не уходит КП с заведомо красным
  чек-листом). Превью цепочки только читает и привязку исполнителя не записывает.
- **`erp.quote.ready_for_approval` (EDS-03).** Публикуется в транзакции, когда виз больше не ждём: последняя виза исполнителя
  или отправка на согласование без шагов виз. КП получает номер ERP (КП-…) при передаче директору, а не при отправке клиенту
  (номер не меняется при отправке; у отклонённых директором КП пропуски номеров допустимы — счётчик ERP без возврата), `version`
  события — версия КП `Quote.version` (сквозная в заявке; D26G-2: повторная отправка после возврата или отзыва поднимает её
  на +1, EDS открывает маршрут новой версии и в чтении помечает прежние `object.superseded_by_version`; решение EDS по другой
  версии ERP не применяет — `stale`); «Новая версия КП» после отказа клиента — новая строка КП той же заявки с тем же номером и версией +1 (уникальна пара номер + версия); `visas` — визы
  по зонам задания (в типичном сценарии — `goods` автора-снабженца и `services` инженера, покрывают `required_zones`);
  `margin_basis: "deal"` (РАСЧ-3 (3)) — `margin_pct`, `cost`, `margin_amount` посчитаны по сделке после всех расходов; у снимков, выпущенных
  раньше, поля нет — там маржа и себестоимость только по строкам, снимок не пересчитывается, карточка Платформы подписывает его «Маржа строк»
  и «Себестоимость строк». То же у аудита `quote.sent_below_floor` (`margin_basis` в `event_params`: нет — `margin_percent` по строкам);
  `required_zones`, `min_margin_pct`, `due`, `eds_letter_id` — из задания расчёта. После передачи директору автор КП в ERP
  не отзывает (409 `QUOTE_AWAITING_DIRECTOR`; событие отзыва для EDS — вопрос Q-C1-E5-1). Компания без клиента CRM — `crm_client_id: null`; КП без
  компании клиента (черновик-калькулятор) на согласование не уходит (`QUOTE_CLIENT_REQUIRED`).
- **`eds.approval.decided` по КП** (закрытый маршрут; решения по документам EDS ERP не касаются): `approve` — ИСХ-номер
  (`outgoing_number`) и `channels` на КП, статус «Готово к отправке» (отправка клиенту разблокирована; `approved_late` —
  отметка «одобрено с опозданием» в журнале КП); с выбранными `channels` ERP **сразу отправляет КП клиенту** по доступным из
  них (ERP-11, решение архитектора 2026-10-28): почта — получатель с e-mail, Telegram — контакт с Telegram у клиента из CRM
  (пишет бот CRM по `quote.sent.channels`), кабинет — контакт, приглашённый или входивший; недоступный канал и остановка
  отправки гейтом или любой сбой (`SEND_FAILED`, `error_detail`) — в `Quote.send_report` (`requested`, `sent_via`,
  `skipped[{channel, reason}]`, `error`) и журнале КП, одобрение в силе (откатывается только точка сохранения отправки),
  менеджеру заявки — уведомление «КП не отправлено по каналу X — отправьте вручную» (`quote.auto_send_failed`); кабинет из
  каналов не исключается (отправленное КП видно в кабинете всегда); повтор события второй отправки не даёт; `return` — черновик с
  комментарием директора; `reject` — КП отклонено (статус `REJECTED`; от отказа клиента его отличает
  `Quote.director_decision = reject` — КП клиенту не уходило, в портале и в сумме сделки его нет). Решение по `quote_version`, отличной от текущей редакции, или по КП, которое
  уже не ждёт одобрения, не применяется — запись в журнал КП; повтор применённого решения — без изменений.
- **Права.** Своей цепочки одобрения директором у ERP нет: код финального утверждения КП удалён из `ErpPermission`
  (`erp-integration.yaml` 0.7.0, ломающее до 1.0 — минором, ADR-0016) и из `platform-rbac.yaml` (`eds.drafts` → ERP
  `quote.review`); данные ролей ERP чистят миграции `accounts/0010`, `integration/0010`. **Отправить одобренное КП клиенту**
  (`quote.send`, `POST /crm/quotes/{id}/send-to-client/`) могут менеджер заявки и директор: с 2026-10-26 код отделён от
  `eds.drafts` и дан разделу `crm.clients` full (решение архитектора, C1-G-4); снабженец-автор, гл. инженер и бухгалтер — 403.
  Объектная проверка (B-008, W16-D1-2): менеджер отправляет КП только своей заявки — `Deal.manager`, сотрудник ERP,
  сопоставленный с менеджером «Создать заявку» (`owner.crm_user_id` передачи и `POST /clients/{id}/requests`); чужую заявку —
  только держатель и `quote.review` (директор, роль с `eds.drafts` full, прежние роли ERP «Расчёт» и «Руководитель»). Сделка
  без менеджера (`Deal.manager = NULL`: заявки до Платформы, портал) — тоже только с `quote.review`. Та же объектная проверка —
  у отзыва публичной ссылки КП (`POST /crm/quotes/{id}/revoke-public-link/`).
- **API КП** (`erp-internal.yaml`, `QuoteSerializer`, C1-G-5): `outgoing_number`, `director_decision`, `director_comment`,
  `send_channels`, `send_report` (ERP-11) — только чтение; решение, комментарий и каналы видят сотрудники своей компании, не покупатель.

## 11. Документы: тело и каталог (ADR-0020, D-DOC1)

`packages/contracts/documents/` — единый формат тела документов EDS и ERP: `body.schema.json` (узлы ProseMirror/Tiptap и
параметры страницы; цвет и шрифт — только из бланка), каталог видов, переменных и блоков с замком `variables.yaml`
(подписи ru, uz-латиница, en; обязательные блоки видов), примеры тел. Рендер — пакет `packages/rt-docs`; устройство, API и
эталоны — [`rt-docs.md`](rt-docs.md). Версии: semver в `$comment` схем; в мажоре — только расширение (новые узлы, атрибуты,
значения enum, коды), потому что выпущенные документы хранят снимок тела; мажор 2 — новый файл `body.v2.schema.json` и
конвертер (§7.1, `documents_compat`). Лимиты: вложенность узлов ≤ 20, таблица ≤ 500 строк, тело ≤ 1 МБ; управляющие символы
(кроме `\t`, `\n`) в теле запрещены и вычищаются на входе (`rt_docs.normalize_body`). Событие бланка — `uz.railtech.erp.letterhead.updated.v1` (P4 волны 18a; имя по правилу L2 «сущность.действие» вместо
`company.letterhead.updated` из ADR-0020), API PDF письма — `eds.yaml` (`/documents/{id}/pdf…`, `/letterhead`); устройство —
[`rt-docs.md`](rt-docs.md) §7.
