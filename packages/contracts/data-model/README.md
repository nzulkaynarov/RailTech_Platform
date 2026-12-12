# Единая модель данных: реестр «как есть» (MODEL-ASIS-1)

Основа единой, живой и версионируемой модели данных Платформы и Cabinet (решение владельца 2026-12-02). Этот слой —
**реестр таблиц, как они есть в коде сегодня**: он выгружается из кода автоматически, ничего не набирается руками, и
CI падает, если код ушёл вперёд реестра.

| Файл | Что внутри |
|---|---|
| `as-is/erp.tables.yaml` | все таблицы ERP: проектные, сторонние пакеты, справочники, связующие (`through`), снимки pghistory, представления |
| `as-is/crm.tables.yaml` | все таблицы CRM, включая таблицы шины `rt_bus_*` |
| `as-is/eds.tables.yaml` | все таблицы EDS, включая таблицы шины |
| `as-is/summary.json` | точные счётчики по системам и итого (таблицы, колонки, связи, ограничения, индексы, мягкое удаление, текстовые колонки «человек / компания / номер») |

## Единая модель (DATA-MODEL-1)

Поверх «как есть» лежит **целевая модель**: `model.yaml` (указатель, области, служебные таблицы), главы `model/<ОБЛАСТЬ>.yaml`,
`model/dictionaries.yaml`, схема `model.schema.json`, журнал `CHANGELOG.md` и вычисляемые расхождения `deviations.yaml`.
Правила — [`docs/architecture/data-standard.md`](../../../docs/architecture/data-standard.md), решение — [ADR-0036](../../../docs/adr/0036-one-data-model.md),
вопросы без решения — [`docs/architecture/data-model-open-questions.md`](../../../docs/architecture/data-model-open-questions.md).

- Проверка: `make -C packages/contracts data-model-check` (входит в `make contracts`): каждая таблица as-is отнесена к одной сущности
  или к служебным; у сущности есть источник и ключ; ссылки на таблицы, колонки, схемы и события существуют; `deviations.yaml` актуален.
- Обновить расхождения: `make -C packages/contracts data-model-deviations` и закоммитить `deviations.yaml`.
- Новая таблица в коде — запись в главе в том же PR. Новая сущность, смена источника или ключа, удаление — «да» владельца (стандарт §2.3);
  остальное — ревью и строка в `CHANGELOG.md`.

Каталог общий для всех слоёв единой модели: параллельные задачи (интерфейсы и др.) пишут рядом, не в другое место.

## Экстракторы

Каждый работает в окружении своей системы, пишет детерминированный YAML (одно и то же в коде — те же байты) и умеет `--check`.

- **ERP** — `apps/erp/backend/scripts/export_data_model.py`, внутри образа backend (`make -C apps/erp data-model`). Источник — реестр
  моделей Django. Проверка (побайтовое сравнение): `make -C apps/erp data-model-check`, её запускает `make -C apps/erp openapi-check`
  (задание CI `erp-schema`, `ci_local erp`). Тест экстрактора на малой модели — `apps/erp/backend/core/tests/test_data_model_export.py`.
- **CRM** — `apps/crm/scripts/export_data_model.py` (`make -C apps/crm data-model`). Источник — метаданные SQLAlchemy 2.0. Проверка —
  тест `apps/crm/backend/tests/unit/test_data_model_register.py` (задание CI `crm-unit`): экстрактор на малой модели, падение
  `--check` при расхождении, свежесть реестра.
- **EDS** — `apps/eds/scripts/export_data_model.py` (`make -C apps/eds data-model`), SQLAlchemy 2.0, общий код
  `scripts/data_model_sqlalchemy.py`. Проверка — `make check-eds` (`data-model-check`).
- **Сводка** — `scripts/data_model_summary.py` читает заголовки трёх реестров; `--check` входит в `make -C packages/contracts check`
  (тест `tests/test_data_model_summary_check.py`).

## Формат

Одна таблица — один блок, одна колонка, ограничение и индекс — одна строка (удобный diff). Строки — flow-YAML (валидный JSON).

- Таблица: `name`, `kind` (`table` | `through` | `history` | `view`), `origin` (`project` | `third_party` | `rt_bus`), `model`
  (метка Django или путь класса SQLAlchemy), `doc` (первая строка docstring модели; нет docstring — поля нет),
  `soft_delete` (какие из `is_active`, `archived_at`, `deleted_at`, `active` есть в таблице), `history` / `history_of`:
  у ERP — таблицы событий pghistory, у CRM и EDS (трекинга нет) — таблицы-журналы по имени (`*_history`, `*_events`, `*_log`,
  `*_versions`, `*_transitions`, `journal`) и связь с записываемой таблицей, если она однозначна; ERP — ещё `provenance`
  (`covered` — наследует `ProvenanceMixin`; `not_yet_covered` и `service` — перечни `core/provenance_models.py`).
- Колонка: `name`, `type` (общий словарь), `native` (тип PostgreSQL как есть), `null`, `pk`, `default` (значение или
  `callable:<путь>`), `db_default` (серверное значение), `fk` (`table`, `column`, `on_delete`), `choices` (коды enum).
- Словарь типов: `string(n)`, `text`, `int`, `bigint`, `decimal(p,s)`, `bool`, `date`, `datetime_tz`, `datetime`, `time`,
  `interval`, `float`, `uuid`, `json`, `file`, `enum`, `binary`, `ip`, `vector(n)`, `tsvector`, `array`, `other`.
  Enum — поле с `choices` (Django) или `sa.Enum`; у CRM и EDS коды живут в CHECK-ограничениях, там они в `constraints`.
- `constraints`: `unique` (в том числе `unique_together` и `UniqueConstraint` с `condition`) и `check` с текстом условия.
  `indexes`: имя, колонки, `unique`, `condition` (`postgresql_where`), `method`.

## Как обновить

После правки моделей — **одна команда**: `make -C packages/contracts data-model-as-is-tables` (три экстрактора в своих окружениях,
затем summary.json); изменения закоммитить в том же PR. Устаревший реестр ловят: ERP — `openapi-check` (`erp-schema`), CRM —
`crm-unit`, EDS — `check-eds`, summary — `make contracts`; сообщение везде одно: «модель данных как есть устарела — выполните
make data-model-as-is-tables».

## Что в сводке про «человек / компания / номер»

`text_record_columns` — число строковых и текстовых колонок без внешнего ключа, имя которых совпало с шаблоном сторожа ED6
(`PATTERNS` в `scripts/records_not_text.py` — единственный список; своих шаблонов у реестра нет) и рядом нет пары `<основа>_id`
или `<основа>_ref`. Это очередь на замену ссылкой на запись: правило то же, что у сторожа контрактов, но счёт идёт по колонкам БД.

Следующие слои единой модели (целевая модель, словарь сущностей, версии) строятся поверх этого реестра отдельными задачами.
