# Единая модель данных: реестр «как есть» (MODEL-ASIS-1)

Основа единой, живой и версионируемой модели данных Платформы и Cabinet (решение владельца 2026-12-02). Этот слой —
**реестр таблиц, как они есть в коде сегодня**: он выгружается из кода автоматически, ничего не набирается руками, и
CI падает, если код ушёл вперёд реестра.

| Файл | Что внутри | Откуда |
|---|---|---|
| `as-is/erp.yaml` | все таблицы ERP: проектные, сторонние пакеты, справочники, связующие (`through`), снимки pghistory, представления | реестр моделей Django (`apps/erp/backend/scripts/export_data_model.py`) |
| `as-is/crm.yaml` | все таблицы CRM, включая таблицы шины `rt_bus_*` | метаданные SQLAlchemy 2.0 (`apps/crm/scripts/export_data_model.py`) |
| `as-is/eds.yaml` | все таблицы EDS, включая таблицы шины | метаданные SQLAlchemy 2.0 (`apps/eds/scripts/export_data_model.py`) |
| `as-is/summary.json` | точные счётчики по системам и итого | заголовки трёх реестров (`packages/contracts/scripts/data_model_summary.py`) |

## Формат

Одна таблица — один блок, одна колонка, ограничение и индекс — одна строка (удобный diff). Строки — flow-YAML (валидный JSON).

- Таблица: `name`, `kind` (`table` | `through` | `history` | `view`), `origin` (`project` | `third_party` | `rt_bus`), `model`
  (метка Django или путь класса SQLAlchemy); ERP — ещё `history` / `history_of` (pghistory) и `provenance`
  (`covered` — наследует `ProvenanceMixin`; `not_yet_covered` и `service` — перечни `core/provenance_models.py`).
- Колонка: `name`, `type` (общий словарь), `native` (тип PostgreSQL как есть), `null`, `pk`, `default` (значение или
  `callable:<путь>`), `db_default` (серверное значение), `fk` (`table`, `column`, `on_delete`), `choices` (коды enum).
- Словарь типов: `string(n)`, `text`, `int`, `bigint`, `decimal(p,s)`, `bool`, `date`, `datetime_tz`, `datetime`, `time`,
  `interval`, `float`, `uuid`, `json`, `file`, `enum`, `binary`, `ip`, `vector(n)`, `tsvector`, `array`, `other`.
  Enum — поле с `choices` (Django) или `sa.Enum`; у CRM и EDS коды живут в CHECK-ограничениях, там они в `constraints`.
- `constraints`: `unique` (в том числе `unique_together` и `UniqueConstraint` с `condition`) и `check` с текстом условия.
  `indexes`: имя, колонки, `unique`, `condition` (`postgresql_where`), `method`.

## Как обновить

После правки моделей: `make -C apps/erp data-model`, `make -C apps/crm data-model`, `make -C apps/eds data-model`, затем
`make -C packages/contracts data-model-summary`; закоммитить изменения реестров в том же PR. Проверка (`--check`,
побайтовое сравнение) входит в `make check-erp`, `make check-crm`, `make check-eds` и `make contracts`. Вывод детерминирован.

Следующие слои единой модели (целевая модель, словарь сущностей, версии) строятся поверх этого реестра отдельными задачами.
