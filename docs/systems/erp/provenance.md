# Происхождение записей в ERP (ADR-0034 §5, срез ИМП-1в)
Статус: действует · Владелец: лид · Обновлено: 2026-12-02

Каждая бизнес-запись ERP знает, **с чего началась и кто её завёл**; каждое значение карточки каталога и цены поставщика
знает, откуда оно, а прежние значения не затираются. Пользователь пока ничего не видит: вкладка «Происхождение и история» —
срез ИМП-2.

## 1. Общая часть и служебная функция

- `core.models.ProvenanceMixin` (абстрактная): `origin_kind` (закрытый перечень ADR: `import`, `letter`, `channel`, `cabinet`,
  `record`, `manual`, `bus_event`, `before_provenance`), `origin_ref` (JSON: форма ссылки зависит от вида — `import_id`,
  `letter_id`, `message_id`, `submission_id`, `type`+`id`, `event_id`; для `manual` ссылки нет), `author_kind` (сотрудник
  Платформы / пользователь Кабинета / внешний отправитель / правило системы) и `author_ref` (идентификатор или название
  правила). Время создания — собственное `created_at` модели. На уровне базы: `NOT NULL` на виде, `CHECK` допустимых видов,
  `CHECK` «автор задан, если вид не `before_provenance`». Значений по умолчанию нет: сырой `INSERT` без начала падает.
- `core.provenance` — **единственный способ** создать и править такие записи: `create(Model, origin=, author=, fields=)`,
  `create_prepared(instance, …)` (собранный, но не сохранённый экземпляр), `update(instance, …, fields=)`, `save_changes(instance, …)`
  (поля уже изменены на месте), `upsert(Model, lookup=, defaults=, …)` (вместо `update_or_create`). Вызов без начала или автора
  — `ProvenanceError`, ничего не сохраняется; прямой `Model(...).save()` новой записи — `ProvenanceRequired`.
  Для DRF — `ProvenanceSerializerMixin`, для админки — `ProvenanceAdminMixin` и `ProvenanceResourceMixin`.
- Начало по пути: экран и API — `manual` + сотрудник; загрузка прайса — `import` с `import_id`, если путь его знает (после
  ИМП-1г), иначе прежние кнопки: `manual` (сотрудник) или `cabinet` (контакт партнёра, `submission_id` — один на загрузку);
  ответ партнёра на запрос цен — `cabinet` + строка запроса; карточка-кандидат из строки КП — `record` (`sales.quoteitem`) +
  правило `catalog.line_candidate`; приёмник шины — `bus_event` с идентификатором события и правилом-приёмником (сегодня ни
  один приёмник ERP не пишет карточки и цены).

## 2. Журнал `field_origins`

Таблица `core_fieldorigin` (модель `core.FieldOrigin`): тип записи, идентификатор, поле, **значение и прежнее значение**, как
получено (`document` / `suggested_accepted` / `manual` / `cabinet_change`), вид и ссылка начала, автор, кто утвердил и когда.
Каждая правка **добавляет** строку; изменять и удалять строки нельзя (триггер базы). Она же — журнал правок карточек и
цен: отдельной таблицы журнала в ERP не заводится (ADR §5 «История» — одна таблица на домен). Журнал сделок, КП и строк
КП остаётся прежним.

## 3. Проверка в CI и перечень исключений

`core/tests/test_provenance_guard.py` обходит все модели ERP. Каждая — одно из трёх: несёт `ProvenanceMixin`; названа в
`NOT_YET_COVERED` (бизнес-запись по ADR §5, общую часть получит в своём срезе); названа в `SERVICE_MODELS` (счётчики,
очереди, справочники, настройки, связи, журналы). Новая модель вне перечней, а также модель в перечне, но уже с общей
частью, роняют тест. К концу ИМП-6 `NOT_YET_COVERED` пуст.

Сами перечни лежат **в коде** — `apps/erp/backend/core/provenance_models.py`, — потому что тесты ERP идут в образе без
каталога `docs/`; этот файл — их описание. Как подключить модель: наследовать `ProvenanceMixin` (и `Meta(ProvenanceMixin.Meta)`),
перевести создание и правку на `core.provenance`, убрать имя из `NOT_YET_COVERED`, миграция — `AddField` со значением
`before_provenance` (`preserve_default=False`), как в `catalog/migrations/0020_provenance.py`.

### Спорные модели: решения

Критерий — ADR §5: всё, что человек видит как карточку, строку документа или документ, — бизнес-запись; служебная таблица
навсегда выпадает из закона, поэтому сомнение решается в пользу `NOT_YET_COVERED`.

| Модель | Решение | Почему |
|---|---|---|
| `sales.DeliveryLine`, `finance.PaymentConfirmation`, `finance.DealPurchaseActual`, `parties.PartnerApplicationDocument` | `NOT_YET_COVERED` | строка подтверждённого заказа; платёжка клиента (Кабинет, бот, почта); закупка по сделке, вводится вручную; документ заявки партнёра |
| `portal.BankDetailsChangeRequest`, `parties.CompanyBankAccount` | `NOT_YET_COVERED` | заявка клиента на смену реквизитов и сами реквизиты компании — запись, у которой важно, кто и откуда её завёл |
| `supply.SupplierOrderShipmentNotice` | `NOT_YET_COVERED` | накладная партнёра об отгрузке — документ, источник и автор уже хранятся отдельными полями |
| `catalog.ProductImage`, `portal.PortalUpload`, `sourcing.Attachment`, `sales.ContractRemark` | `NOT_YET_COVERED` | файлы и замечания с файлом, которые кто-то загрузил: документ в смысле ADR (как `catalog.ProductDocument`) |
| `portal.PortalMessage`, `portal.QuoteComment`, `integration.CommercialSigningRequest`, `inventory.StockMovement`, `inventory.TraceUnit` | служебные | проекция чата (переписку ведёт CRM), комментарий-реплика, очередь подписи, складской журнал и разрез прослеживаемости: у них своя хронология, карточкой или документом человек их не видит |

Покрыты в ИМП-1в: `catalog.Product` (карточка каталога) и `catalog.SupplierOffer` (цена поставщика). Старые записи получили
`before_provenance`; автор цены взят из сохранённого «кто создал» (контекст первого снимка истории цены), где его нет — пусто.

## 4. Хвосты среза

Правки карточки мимо службы остаются, не меняя поля начала: счётчик спроса (`demand_count`) и слияние дублей
(`catalog/merging.py`, перенос цен на выжившую карточку); сырые `QuerySet.update()` в миграциях и тестах. Они не теряют
начало записи, но не пишут строки журнала. Их переводят следующие срезы вместе с приёмниками шины ИМП-4 и ИМП-5.
