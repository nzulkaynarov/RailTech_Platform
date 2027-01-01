# Единая модель данных: реестр интерфейсов «как есть» (MODEL-ASIS-2)

Физический уровень единой модели данных (решение владельца 2026-12-02), слой интерфейсов: схемы и поля, которые
**извлекаются из контрактов автоматически**. Таблицы БД — отдельный слой (`README.md`, MODEL-ASIS-1); каталог `as-is/`
общий, инструмент трогает только свои файлы (`interfaces.*.yaml`, `interfaces.summary.json`, `events.yaml`).

| Файл | Что внутри |
|---|---|
| `as-is/interfaces.<контракт>.yaml` | по одному на `openapi/<контракт>.yaml`: версия OpenAPI, все `x-*` документа, именованные схемы с полями (по строке на поле) и `used_by` (по operationId в строке) — операции, где схема (прямо или через вложенные) в запросе и в ответе |
| `as-is/events.yaml` | конверт один раз, общие `$defs` доменов, схема `data` каждого типа события, `publisher` и `subscribers` из `bus/subscriptions.yaml` |
| `as-is/interfaces.summary.json` | «понятия» с различными именами свойств, формы (money, ссылки на человека и товар, error, pagination), значения enum не в lower_case, версия OpenAPI по файлам |

## Поле

`type`, `format`, `nullable`, `required`, `enum`, `const`, `max_length`, `min_length`, `pattern`, `minimum`, `maximum`,
`default`, `description` (первая строка), `x` (расширения `x-*`), `ref` (только имя цели), `items`, `properties`,
`allOf`/`oneOf`/`anyOf` как есть. `nullable` 3.0 (`nullable: true`) и 3.1 (`type: [x, 'null']`, `anyOf` с null) — одно
`nullable: true`. Безымянные схемы внутри операций в реестр схем не входят (на них смотрят только счётчики форм).

## Сводка

Таблица «понятие → шаблон имени свойства» одна, она в `scripts/data_model_as_is.py` (`CONCEPT_PATTERNS`) и печатается в
сводке рядом с результатом (`concepts.<понятие>.pattern`, `distinct_names`, `names`). Шаблон — к имени целиком без учёта
регистра; имена-флаги `has_/is_/can_/show_/allow_` не считаются; имя может попасть в несколько понятий. Формы и регистр
enum — разделы `forms` и `enum_case`; `openapi_versions` — версия по файлам.

## Чисел в git нет

Счётчики (операции, схемы, свойства, частоты имён и форм) в файлы реестра не пишутся (GEN-REGISTRY-1): они менялись от
любого нового свойства, и параллельные PR конфликтовали в одной строке без расхождения по смыслу. Всё считается из
контрактов на месте: полная сводка — `uv run python scripts/data_model_as_is.py --report` (из `packages/contracts`),
в коде — `data_model_as_is.summary()` (так берёт числа `data_model_check.py`). В git — только множества, по элементу в
строке. Новый раздел реестра делается так же: ни итогов, ни порядка «по частоте».

## Как обновить

`make data-model-as-is-interfaces` (запись) после правки контракта; результат — в тот же PR. Устаревший реестр ловит
`make -C packages/contracts data-model-as-is-interfaces-check` — он стоит в `make test` пакета, то есть в `make contracts` и CI, и
ничего не перезаписывает (`generate` реестр не пишет): «реестр интерфейсов устарел — выполните make data-model-as-is-interfaces».
Тот же контроль — тест `tests/test_data_model_as_is.py`.
