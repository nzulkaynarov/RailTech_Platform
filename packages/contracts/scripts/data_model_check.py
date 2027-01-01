"""Проверка единой модели данных (DATA-MODEL-1): model.yaml + главы + справочники против реестра «как есть».

    uv run python scripts/data_model_check.py            # проверка (входит в make contracts через data-model-check)
    uv run python scripts/data_model_check.py --write    # перегенерировать deviations.yaml

Что проверяется (текст ошибки говорит, что сделать):
  а) модель проходит model.schema.json;
  б) КАЖДАЯ таблица as-is отнесена ровно к одной сущности или внесена в список служебных (service_tables); новая таблица
     без записи в модели — красный;
  в) у каждой сущности есть система-источник и ключ тождества (у «unresolved» — номер открытого вопроса);
  г) deviations.yaml — вычисленные расхождения «цель минус как есть» — совпадает с тем, что даёт модель и as-is сейчас;
  плюс: ссылки на таблицы, колонки, схемы контрактов, события и пути копий справочников существуют; описание атрибутов
  «complete» покрывает все колонки таблицы; в CHANGELOG.md первой стоит версия модели.

Правила и вид записей — docs/architecture/data-standard.md, ADR-0036, packages/contracts/data-model/README.md.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import data_model_as_is
import yaml
from data_model_common import is_text_instead_of_record
from jsonschema import Draft202012Validator

CONTRACTS = Path(__file__).resolve().parent.parent
REPO = CONTRACTS.parent.parent
DATA_MODEL = CONTRACTS / "data-model"
AS_IS = DATA_MODEL / "as-is"
ALLOWLIST = CONTRACTS / "records-not-text-allowlist.json"
DECISIONS_FILE = REPO / "docs/DECISIONS.md"
OPEN_QUESTIONS = REPO / "docs/architecture/data-model-open-questions.md"
CONCEPTS = ("person_ref", "company_ref", "product_ref", "email", "phone", "inn", "currency", "unit", "status")
SYSTEMS = ("crm", "erp", "eds")
ROLES = ("record", "copy", "link", "journal", "support")  # роли, которые идут в счёт покрытия; shared — нет
INSIDE = ("staff", "capability")  # внутри: всем сотрудникам / по отдельной возможности (secret — никому)
OUTSIDE = ("none", "public", "client", "partner")  # снаружи: никому / без входа / клиенту / партнёру-владельцу записи
LABELS = ("pd", "pd_masked", "bank")
SERVICE_CATEGORIES = ("bus", "framework", "scheduler", "idempotency", "session", "internal_state")
MONEY_NAME = re.compile(r"(amount|price|cost|margin|sum|total|balance|paid)", re.IGNORECASE)
BUSINESS_KINDS = ("master", "operation", "document")
STALE_HINT = (
    "модель изменилась или as-is ушёл вперёд — выполните make -C packages/contracts data-model-deviations "
    "и закоммитьте deviations.yaml"
)
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _read_yaml(path: Path) -> Any:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_LOADER)


# ---------------------------------------------------------------- загрузка


def load_model() -> dict[str, Any]:
    """Один документ из указателя model.yaml, глав сущностей и файла справочников."""
    pointer = _read_yaml(DATA_MODEL / "model.yaml")
    chapters = pointer.pop("chapters", [])
    dictionaries_file = pointer.pop("dictionaries_file", None)
    entities: list[dict[str, Any]] = []
    problems: list[str] = []
    for rel in chapters:
        chapter = _read_yaml(DATA_MODEL / rel)
        for entity in chapter.get("entities", []):
            if entity.get("area") != chapter.get("area"):
                problems.append(
                    f"{rel}: сущность {entity.get('id')} лежит в главе {chapter.get('area')}, "
                    f"а её область {entity.get('area')}"
                )
            entities.append(entity)
    pointer["entities"] = entities
    pointer["dictionaries"] = (
        _read_yaml(DATA_MODEL / dictionaries_file).get("dictionaries", []) if dictionaries_file else []
    )
    pointer["_load_problems"] = problems
    return pointer


def cache_source_errors(did: str, operation: str) -> list[str]:
    """Операция-источник кэша справочника («файл метод путь») должна быть в OpenAPI контракта."""
    file_name, method, path = operation.split(" ", 2)
    spec_file = CONTRACTS / "openapi" / f"{file_name}.yaml"
    if not spec_file.exists():
        return [f"{did}: источник кэша «{operation}» — контракта {file_name}.yaml нет"]
    paths = (_read_yaml(spec_file) or {}).get("paths", {})
    if method.lower() not in (paths.get(path) or {}):
        return [f"{did}: источник кэша «{operation}» — такой операции нет в {file_name}.yaml"]
    return []


def load_as_is() -> dict[str, Any]:
    tables: dict[str, dict[str, Any]] = {}
    for system in SYSTEMS:
        for table in _read_yaml(AS_IS / f"{system}.tables.yaml")["tables"]:
            tables[f"{system}.{table['name']}"] = table
    events = set(_read_yaml(AS_IS / "events.yaml")["events"])
    return {"tables": tables, "events": {e.removeprefix("uz.railtech.") for e in events}, "_schemas": {}}


def schemas_of(as_is: dict[str, Any], contract: str) -> set[str] | None:
    """Имена схем одного контракта (файл as-is/interfaces.<контракт>.yaml); None — такого контракта нет."""
    cache: dict[str, set[str] | None] = as_is["_schemas"]
    if contract not in cache:
        path = AS_IS / f"interfaces.{contract}.yaml"
        cache[contract] = set(_read_yaml(path).get("schemas", {})) if path.exists() else None
    return cache[contract]


def open_question_numbers() -> set[str]:
    if not OPEN_QUESTIONS.exists():
        return set()
    return set(re.findall(r"^### (Q-\d{2})\b", OPEN_QUESTIONS.read_text(encoding="utf-8"), re.MULTILINE))


def load_allowlist() -> list[dict[str, str]]:
    return json.loads(ALLOWLIST.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- проверка


def parse_access(spec: str) -> tuple[str, set[str], set[str]]:
    """«внутри/снаружи+метки» -> (внутри, {снаружи}, {метки}); «secret» — (secret, {none}, ∅)."""
    head, *labels = spec.split("+")
    if head == "secret":
        return "secret", {"none"}, set(labels)
    inside, _, outside = head.partition("/")
    return inside, set(outside.split(",")) if outside else set(), set(labels)


def assignments(model: dict[str, Any]) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Таблица → (сущность, роль); повторное отнесение — ошибка."""
    owner: dict[str, tuple[str, str]] = {}
    errors: list[str] = []
    for entity in model["entities"]:
        for role in ROLES:
            for table in (entity.get("tables") or {}).get(role, []):
                if table in owner:
                    errors.append(
                        f"таблица {table} отнесена дважды: {owner[table][0]} ({owner[table][1]}) "
                        f"и {entity['id']} ({role}); "
                        "одна таблица — одна сущность, остальным она указывается в tables.shared"
                    )
                else:
                    owner[table] = (entity["id"], role)
    return owner, errors


def validate(model: dict[str, Any], as_is: dict[str, Any]) -> list[str]:
    errors: list[str] = list(model.get("_load_problems", []))
    doc = {k: v for k, v in model.items() if not k.startswith("_")}
    schema = json.loads((DATA_MODEL / "model.schema.json").read_text(encoding="utf-8"))
    for err in sorted(Draft202012Validator(schema).iter_errors(doc), key=lambda e: list(e.absolute_path)):
        path = list(err.absolute_path)
        if len(path) > 1 and path[0] == "entities" and isinstance(path[1], int):
            path[1] = doc["entities"][path[1]].get("id", path[1])  # понятнее номера в списке
        where = "/".join(str(p) for p in path) or "(корень)"
        errors.append(f"model.schema.json: {where}: {err.message}")
    if errors:  # дальше нужна корректная форма
        return errors

    tables = as_is["tables"]
    area_codes = [a["code"] for a in model["areas"]]
    ids = [e["id"] for e in model["entities"]]
    entity_by_id = {e["id"]: e for e in model["entities"]}
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        errors.append(f"сущность {dup} записана дважды")
    codes = [e["code"] for e in model["entities"]]
    for dup in sorted({c for c in codes if codes.count(c) > 1}):
        errors.append(f"код сущности `{dup}` повторяется: код один на всю модель")
    for dup in sorted({c for c in area_codes if area_codes.count(c) > 1}):
        errors.append(f"область {dup} записана дважды")

    service = [s["table"] for s in model["service_tables"]]
    for dup in sorted({t for t in service if service.count(t) > 1}):
        errors.append(f"служебная таблица {dup} записана дважды")

    for item in model["service_tables"]:
        if item["category"] not in SERVICE_CATEGORIES:
            errors.append(f"служебная таблица {item['table']}: категория {item['category']} вне списка")
        if len((item.get("why") or "").strip()) < 15:
            errors.append(
                f"служебная таблица {item['table']}: укажите why — почему в таблице нет бизнес-данных "
                "(не короче 15 знаков); бизнес-таблица в служебные не уходит"
            )

    # (б) каждая таблица as-is — ровно в одном месте
    owner, dup_errors = assignments(model)
    errors += dup_errors
    for table in sorted(set(owner) | set(service)):
        if table not in tables:
            errors.append(
                f"в модели названа таблица {table}, которой нет в as-is: переименована или удалена — поправьте модель"
            )
    for table in sorted(set(owner) & set(service)):
        errors.append(f"таблица {table} и в сущности {owner[table][0]}, и в service_tables: оставьте одно место")
    for table in sorted(set(tables) - set(owner) - set(service)):
        errors.append(
            f"таблица {table} есть в as-is, но не отнесена ни к одной сущности модели и не внесена в service_tables: "
            "добавьте её в tables сущности (packages/contracts/data-model/model/<область>.yaml) или заведите сущность "
            "(новая сущность — решение владельца, docs/architecture/data-standard.md §2.3)"
        )

    contract_schemas = {
        name: schemas_of(as_is, name)
        for name in {s.split(":")[0] for e in model["entities"] for s in (e.get("contracts") or {}).get("schemas", [])}
    }
    for entity in model["entities"]:
        eid = entity["id"]
        if entity["area"] not in area_codes:
            errors.append(f"{eid}: области {entity['area']} нет в areas")
        if not eid.startswith(entity["area"] + "-"):
            errors.append(f"{eid}: код сущности должен начинаться с кода области {entity['area']}")
        # (в) источник и ключ
        if entity["system_of_record"] == "unresolved" and "open_question" not in entity:
            errors.append(
                f"{eid}: система-источник не решена — укажите open_question "
                "(номер вопроса в data-model-open-questions.md)"
            )
        if entity["kind"] == "copy":
            sources = [entity_by_id.get(ref) for ref in entity.get("copy_of", [])]
            if not sources or any(src is None for src in sources):
                errors.append(f"{eid}: у копии нет copy_of или названной сущности нет в модели")
            else:
                for src in sources:
                    if src is not None and entity["system_of_record"] != src["system_of_record"]:
                        errors.append(
                            f"{eid}: копия считается источником {src['system_of_record']} своей сущности "
                            f"{src['id']}, а не {entity['system_of_record']}"
                        )
        if entity["status"] == "planned" and (entity.get("tables") and any(entity["tables"].get(r) for r in ROLES)):
            errors.append(f"{eid}: у запланированной сущности нет таблиц; она ещё не существует")
        if entity["status"] == "deprecated" and entity.get("replaced_by") not in entity_by_id:
            errors.append(f"{eid}: у устаревшей сущности нужен replaced_by с существующей сущностью")
        if entity.get("replaced_by") and entity["replaced_by"] not in entity_by_id:
            errors.append(f"{eid}: replaced_by {entity['replaced_by']} — такой сущности нет")
        if (
            entity["status"] == "exists"
            and not any((entity.get("tables") or {}).get(r) for r in ROLES)
            and not (entity.get("contracts") or {})
        ):
            errors.append(
                f"{eid}: существующая сущность без таблиц и без контракта; если её нет в коде — status planned"
            )
        own_tables = {t for r in ROLES for t in (entity.get("tables") or {}).get(r, [])}
        for table in (entity.get("tables") or {}).get("shared", []):
            if table not in tables:
                errors.append(f"{eid}: shared-таблицы {table} нет в as-is")
        # контракты
        contracts = entity.get("contracts") or {}
        for ref in contracts.get("schemas", []):
            contract, _, name = ref.partition(":")
            names = contract_schemas.get(contract)
            if names is None:
                errors.append(f"{eid}: контракта `{contract}` нет в as-is/interfaces.*.yaml (ссылка {ref})")
            elif name not in names:
                errors.append(f"{eid}: схемы {ref} нет в as-is: переименована или удалена")
        for event in contracts.get("events", []):
            if event not in as_is["events"]:
                errors.append(f"{eid}: события {event} нет в as-is/events.yaml")
        for path in contracts.get("files", []):
            if not (CONTRACTS / path).exists():
                errors.append(f"{eid}: файла контракта packages/contracts/{path} нет")
        # владение по атрибутам
        for group in entity.get("ownership", []):
            for ref in group["columns"]:
                table, _, column = ref.rpartition(".")
                if table not in own_tables and table not in (entity.get("tables") or {}).get("shared", []):
                    errors.append(f"{eid}: в группе «{group['group']}» колонка {ref}: таблица не принадлежит сущности")
                elif table not in tables or column not in {c["name"] for c in tables[table]["columns"]}:
                    errors.append(f"{eid}: в группе «{group['group']}» колонки {ref} нет в as-is")
        # атрибуты
        for block in entity.get("attributes", []):
            table = block["table"]
            if table not in own_tables:
                errors.append(f"{eid}: атрибуты описаны для {table}, а такой таблицы у сущности нет")
                continue
            if table not in tables:
                continue
            columns = {c["name"] for c in tables[table]["columns"]}
            for column, spec in block["columns"].items():
                if column not in columns:
                    errors.append(f"{eid}: колонки {table}.{column} нет в as-is (переименована или удалена)")
                _check_access(eid, f"{table}.{column}", spec, errors)
            unnamed = sorted(columns - set(block["columns"]))
            if unnamed:
                errors.append(
                    f"{eid}: у описанной таблицы {table} есть колонки без класса: {', '.join(unnamed)} — "
                    "назови класс атрибута (внутри/снаружи, например staff/none) в data-model/model/"
                    f"{entity['area']}.yaml; молчаливого класса по умолчанию нет"
                )
            for column in block.get("unreviewed", []):
                if column not in block["columns"]:
                    errors.append(f"{eid}: {table}.{column} в unreviewed, но класса у колонки нет")
            errors += _exposure_errors(eid, entity, block, as_is)

    # справочники
    for dic in model["dictionaries"]:
        did = dic["id"]
        source = dic["source"]
        if source.startswith("contract:"):
            if not (CONTRACTS / source.removeprefix("contract:")).exists():
                errors.append(f"{did}: источник {source}: файла нет")
        elif source not in entity_by_id:
            errors.append(f"{did}: источник {source} — такой сущности нет")
        for table in dic.get("tables", []):
            if table not in tables:
                errors.append(f"{did}: таблицы {table} нет в as-is")
        for copy in dic.get("copies", []):
            if not (REPO / copy["where"]).exists():
                errors.append(
                    f"{did}: копия списка {copy['where']} — файла нет (перенесён или удалён: поправьте справочник)"
                )
        for cache in dic.get("caches", []):
            if not (REPO / cache["where"]).exists():
                errors.append(f"{did}: кэш списка {cache['where']} — файла нет (перенесён или удалён)")
            errors.extend(cache_source_errors(did, cache["source_operation"]))
        if dic.get("replaced_by") and dic["replaced_by"] not in {d["id"] for d in model["dictionaries"]}:
            errors.append(f"{did}: replaced_by {dic['replaced_by']} — такого справочника нет")
    dids = [d["id"] for d in model["dictionaries"]]
    for dup in sorted({d for d in dids if dids.count(d) > 1}):
        errors.append(f"справочник {dup} записан дважды")

    known = open_question_numbers()
    for item in [*model["entities"], *model["dictionaries"]]:
        question = item.get("open_question")
        if question and question not in known:
            errors.append(
                f"{item['id']}: вопрос {question} не найден в docs/architecture/data-model-open-questions.md "
                "(заголовок «### Q-NN»)"
            )

    errors += _decision_errors(model)
    errors += _changelog_errors(model)
    return errors


def _check_access(eid: str, where: str, spec: str, errors: list[str]) -> None:
    inside, outside, labels = parse_access(spec)
    if inside != "secret" and inside not in INSIDE:
        errors.append(f"{eid}: {where}: «{spec}» — внутри должно быть одно из {', '.join(INSIDE)} (или secret)")
        return
    if not outside or not outside <= set(OUTSIDE):
        errors.append(f"{eid}: {where}: «{spec}» — снаружи должно быть {', '.join(OUTSIDE)} (client,partner — оба)")
        return
    if "none" in outside and len(outside) > 1:
        errors.append(f"{eid}: {where}: «{spec}» — «none» (никому снаружи) нельзя сочетать с другими")
    if "public" in outside and len(outside) > 1:
        errors.append(f"{eid}: {where}: «{spec}» — «public» уже включает всех, client и partner не нужны")
    if inside == "secret" and labels:
        errors.append(f"{eid}: {where}: у secret меток нет, секрет не показывают никому")


def portal_properties(as_is: dict[str, Any], schema_ref: str) -> set[str]:
    """Свойства схемы «erp-portal:Имя» из as-is; пусто, если схемы нет."""
    contract, _, name = schema_ref.partition(":")
    cache: dict[str, Any] = as_is.setdefault("_portal", {})
    if contract not in cache:
        path = AS_IS / f"interfaces.{contract}.yaml"
        cache[contract] = _read_yaml(path).get("schemas", {}) if path.exists() else {}
    return set((cache[contract].get(name) or {}).get("properties", []))


def _exposure_errors(eid: str, entity: dict[str, Any], block: dict[str, Any], as_is: dict[str, Any]) -> list[str]:
    """Колонка, которая уходит клиенту или партнёру через схему erp-portal, не может быть закрыта снаружи."""
    errors = []
    if not block["table"].startswith("erp."):
        return errors  # портал — это API ERP; сверять с ним колонки CRM и EDS нечем
    portal = [s for s in (entity.get("contracts") or {}).get("schemas", []) if s.startswith("erp-portal:")]
    exposed: dict[str, str] = {}
    for schema in portal:
        for prop in portal_properties(as_is, schema):
            if prop in block["columns"]:
                exposed.setdefault(prop, schema)
    for column, ref in (block.get("exposed_as") or {}).items():
        schema, _, prop = ref.partition(".")
        if prop not in portal_properties(as_is, schema):
            errors.append(f"{eid}: {block['table']}.{column}: в exposed_as указано {ref}, такого поля в контракте нет")
        elif column not in block["columns"]:
            errors.append(f"{eid}: {block['table']}.{column}: в exposed_as есть, а класса у колонки нет")
        else:
            exposed[column] = f"{schema}.{prop}"
    for column, schema in sorted(exposed.items()):
        _, outside, _ = parse_access(block["columns"][column])
        if outside == {"none"}:
            errors.append(
                f"{eid}: {block['table']}.{column} отдаётся наружу через контракт {schema}, а в модели закрыта снаружи "
                f"({block['columns'][column]}): исправьте класс (client или partner) либо уберите поле из контракта"
            )
    return errors


def _decision_errors(model: dict[str, Any]) -> list[str]:
    """Принятое решение должно ссылаться на строку DECISIONS с существующей датой (docs/DECISIONS.md)."""
    if not DECISIONS_FILE.exists():
        return []
    text = DECISIONS_FILE.read_text(encoding="utf-8")
    dates = set(re.findall(r"^\| (\d{4}-\d{2}-\d{2}) \|", text, re.MULTILINE))
    history = REPO / "docs/history"
    if history.exists():
        for path in history.glob("decisions-*.md"):
            dates |= set(re.findall(r"^\| (\d{4}-\d{2}-\d{2}) \|", path.read_text(encoding="utf-8"), re.MULTILINE))
    errors = []
    for item in [*model["entities"], *model["dictionaries"]]:
        for decision in item.get("decisions", []):
            for date in re.findall(r"DECISIONS (\d{4}-\d{2}-\d{2})", decision):
                if date not in dates:
                    errors.append(f"{item['id']}: решение «{decision}»: в docs/DECISIONS.md нет строки с датой {date}")
    return errors


def _changelog_errors(model: dict[str, Any]) -> list[str]:
    path = DATA_MODEL / "CHANGELOG.md"
    if not path.exists():
        return ["data-model/CHANGELOG.md нет: каждое изменение модели — строка журнала"]
    match = re.search(r"^## (\d+\.\d+\.\d+)\b", path.read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        return ["CHANGELOG.md: нет заголовка версии «## X.Y.Z»"]
    if match.group(1) != model["model_version"]:
        return [
            f"CHANGELOG.md: первая версия {match.group(1)}, а model_version {model['model_version']}: "
            "добавьте запись журнала или поправьте версию"
        ]
    text = path.read_text(encoding="utf-8")
    section = text.split("\n## ", 2)[1] if "\n## " in text else text
    found = re.search(r"Служебных таблиц: (\d+)", section)
    if not found or int(found.group(1)) != len(model["service_tables"]):
        return [
            f"CHANGELOG.md: в записи {model['model_version']} нужна строка «Служебных таблиц: "
            f"{len(model['service_tables'])}»: список service_tables изменился — опишите, что и почему перенесено"
        ]
    return []


# ---------------------------------------------------------------- расхождения «цель минус как есть»


def build_deviations(model: dict[str, Any], as_is: dict[str, Any]) -> dict[str, Any]:
    tables: dict[str, dict[str, Any]] = as_is["tables"]
    owner, _ = assignments(model)
    service = {s["table"] for s in model["service_tables"]}
    entity_kind = {e["id"]: e["kind"] for e in model["entities"]}

    def where(table: str) -> str:
        return owner[table][0] if table in owner else "service"

    # D1: одна вещь в нескольких хранилищах
    d1: list[dict[str, Any]] = []
    for e in model["entities"]:
        if e["kind"] == "copy":
            continue
        record = (e.get("tables") or {}).get("record", [])
        systems = sorted({t.split(".")[0] for t in record})
        sor = e["system_of_record"]
        extra = [s for s in systems if s != sor] if sor in SYSTEMS else systems[1:] if len(systems) > 1 else []
        also = e.get("also_stores", [])
        if extra or also:
            d1.append(
                {
                    "entity": e["id"],
                    "code": e["code"],
                    "system_of_record": sor,
                    "record_in": systems,
                    "tables": sorted(record),
                    **({"also_stores_data_of": also} if also else {}),
                    **({"in_transition": e["transition"]} if e.get("transition") else {}),
                }
            )

    # D2: текст вместо ссылки — колонки БД (правило сторожа ED6) и свойства контрактов (allowlist)
    by_owner: dict[str, list[str]] = defaultdict(list)
    for name, table in tables.items():
        for column in table["columns"]:
            if is_text_instead_of_record(table, column):
                by_owner[where(name)].append(f"{name}.{column['name']}")
    d2_db = [{"entity": k, "columns": sorted(v)} for k, v in sorted(by_owner.items())]
    schema_owner: dict[str, str] = {}
    for e in model["entities"]:
        for ref in (e.get("contracts") or {}).get("schemas", []):
            schema_owner.setdefault(ref, e["id"])
    allow_by_file: dict[str, int] = defaultdict(int)
    allow_attributed = 0
    for item in load_allowlist():
        allow_by_file[item["file"].removesuffix(".yaml")] += 1
        if f"{item['file'].removesuffix('.yaml')}:{item['schema']}" in schema_owner:
            allow_attributed += 1
    allowlist_total = sum(allow_by_file.values())

    # D3: справочник в нескольких хранилищах или в списках кода
    d3: list[dict[str, Any]] = []
    for d in model["dictionaries"]:
        systems = sorted({t.split(".")[0] for t in d.get("tables", [])})
        copies = d.get("copies", [])
        if len(systems) > 1 or copies:
            d3.append({"dictionary": d["id"], "source": d["source"], "systems": systems, "copies_in_code": len(copies)})

    # D4: сущность без происхождения записи
    d4_erp = sorted(n for n, t in tables.items() if n.startswith("erp.") and t.get("provenance") == "not_yet_covered")
    d4_other: list[str] = []
    for e in model["entities"]:
        if e["kind"] not in BUSINESS_KINDS:
            continue
        for name in (e.get("tables") or {}).get("record", []):
            if name.startswith("erp.") or name not in tables:
                continue
            if "origin_kind" not in {c["name"] for c in tables[name]["columns"]}:
                d4_other.append(name)
    d4_other.sort()
    # бизнес-таблицы ERP, которые перечень происхождения ERP относит к служебным: происхождения у них нет
    d4_erp_service_business = sorted(
        name
        for name, (eid, role) in owner.items()
        if name.startswith("erp.")
        and tables[name].get("provenance") == "service"
        and role == "record"
        and entity_kind[eid] in BUSINESS_KINDS
    )

    # D7: служебные таблицы — список для ревью (изменение — строка CHANGELOG)
    d7 = [
        {
            "table": item["table"],
            "category": item["category"],
            "why": item["why"],
            **(
                {
                    "money_like_columns": sorted(
                        c["name"] for c in tables[item["table"]]["columns"] if MONEY_NAME.search(c["name"])
                    )
                }
                if any(MONEY_NAME.search(c["name"]) for c in tables[item["table"]]["columns"])
                else {}
            ),
        }
        for item in sorted(model["service_tables"], key=lambda x: x["table"])
    ]

    # D5: источник не решён
    d5 = [
        {"entity": e["id"], "code": e["code"], "open_question": e["open_question"]}
        for e in model["entities"]
        if e["system_of_record"] == "unresolved"
    ]

    summary = data_model_as_is.summary()  # числа считаются из контрактов: в git их нет (GEN-REGISTRY-1)
    enums = summary["enum_case"]["enums_by_family"]
    d6 = {
        "money_property_forms": len(summary["forms"]["money"]["property_forms"]),
        "error_response_schemas": len(summary["forms"]["error"]["error_response_schemas"]),
        "enums_not_lower_case": sum(v for k, v in enums.items() if k != "lower"),
    }
    # число различных имён по понятию растёт от обычного нового свойства: только в --report, не в файле (GEN-REGISTRY-1)
    distinct_names = {c: summary["concepts"][c]["distinct_names"] for c in CONCEPTS}

    kinds: dict[str, int] = defaultdict(int)
    statuses: dict[str, int] = defaultdict(int)
    for e in model["entities"]:
        kinds[e["kind"]] += 1
        statuses[e["status"]] += 1
    roles: dict[str, int] = defaultdict(int)
    for _, role in owner.values():
        roles[role] += 1
    described = sum(len(b["columns"]) for e in model["entities"] for b in e.get("attributes", []))
    described_entities = [e["id"] for e in model["entities"] if e.get("attributes")]
    block_columns = sum(len(tables[b["table"]]["columns"]) for e in model["entities"] for b in e.get("attributes", []))
    all_columns = sum(len(t["columns"]) for t in tables.values())
    real_tables = [n for n, t in tables.items() if t["kind"] != "view"]
    referenced_events = {ev for e in model["entities"] for ev in (e.get("contracts") or {}).get("events", [])}
    referenced_schemas = {s for e in model["entities"] for s in (e.get("contracts") or {}).get("schemas", [])}
    inside_classes = {"staff": 0, "capability": 0, "secret": 0}
    outside_classes = {"none": 0, "public": 0, "client": 0, "partner": 0}
    label_classes = {label: 0 for label in LABELS}
    unreviewed = 0
    for e in model["entities"]:
        for block in e.get("attributes", []):
            unreviewed += len(block.get("unreviewed", []))
            for spec in block["columns"].values():
                inside, outside, labels = parse_access(spec)
                inside_classes[inside] += 1
                for token in outside:
                    outside_classes[token] += 1
                for label in labels:
                    label_classes[label] += 1

    schemas_total: dict[str, int] = {}
    for contract in ("crm", "eds", "erp-integration", "erp-internal", "erp-portal", "platform-bff"):
        schemas_total[contract] = len(schemas_of(as_is, contract) or ())
    schemas_bound: dict[str, int] = defaultdict(int)
    for ref in referenced_schemas:
        schemas_bound[ref.split(":")[0]] += 1
    reference_entities = sum(1 for e in model["entities"] if e["kind"] == "reference")

    report = {
        "contract_distinct_property_names": distinct_names,
        "as_is": {
            "tables": len(real_tables),
            "views": len(tables) - len(real_tables),
            "columns": all_columns,
            "events": len(as_is["events"]),
        },
        "model": {
            "areas": len(model["areas"]),
            "entities": len(model["entities"]),
            "entities_by_kind": dict(sorted(kinds.items())),
            "entities_by_status": dict(sorted(statuses.items())),
            "dictionaries": len(model["dictionaries"]),
            "tables_assigned_to_entities": sum(1 for t in owner if tables[t]["kind"] != "view"),
            "tables_service": sum(1 for t in service if tables[t]["kind"] != "view"),
            "views_service": sum(1 for t in service if tables[t]["kind"] == "view"),
            "tables_unassigned": len([t for t in real_tables if t not in owner and t not in service]),
            "table_roles": dict(sorted(roles.items())),
            "entities_with_attributes": len(described_entities),
            "attributes_described": described,
            "attributes_in_described_tables": block_columns,
            "columns_total": all_columns,
            "events_referenced": len(referenced_events),
            "schemas_referenced": len(referenced_schemas),
            "attributes_unreviewed_class_assigned_from_old_default": unreviewed,
            "attributes_reviewed": described - unreviewed,
            "inside_classes": inside_classes,
            "outside_classes": outside_classes,
            "label_classes": label_classes,
            "schemas_bound_by_contract": {k: f"{schemas_bound.get(k, 0)} из {v}" for k, v in schemas_total.items()},
            "reference_entities": reference_entities,
        },
    }
    counts = {
        "deviations": {
            "split_store_entities": len(d1),
            "text_instead_of_ref_db_columns": sum(len(x["columns"]) for x in d2_db),
            "text_instead_of_ref_contract_properties": allowlist_total,
            "dictionaries_in_several_places": len(d3),
            "dictionary_copies_in_code": sum(x["copies_in_code"] for x in d3),
            "erp_tables_without_provenance": len(d4_erp),
            "erp_business_tables_listed_as_service": len(d4_erp_service_business),
            "crm_eds_business_tables_without_provenance": len(d4_other),
            "service_tables": len(d7),
            "service_tables_with_money_like_columns": sum(1 for x in d7 if "money_like_columns" in x),
            "entities_with_unresolved_source": len(d5),
            "contract_money_property_forms": d6["money_property_forms"],
            "contract_error_response_schemas": d6["error_response_schemas"],
            "contract_enums_not_lower_case": d6["enums_not_lower_case"],
        },
    }
    return {
        "generated_from": {"model_version": model["model_version"], "as_is": "packages/contracts/data-model/as-is"},
        "_report": report,
        "counts": counts,
        "D1_split_store": d1,
        "D2_text_instead_of_ref": {
            "db_columns_by_entity": d2_db,
            "contract_properties_by_file": dict(sorted(allow_by_file.items())),
            "contract_properties_in_entity_schemas": allow_attributed,
        },
        "D3_dictionaries_in_several_places": d3,
        "D4_no_provenance": {
            "erp_not_yet_covered": d4_erp,
            "erp_business_tables_listed_as_service": d4_erp_service_business,
            "crm_eds_business_tables_without_origin_kind": d4_other,
        },
        "D5_source_unresolved": d5,
        "D6_contract_forms": d6,
        "D7_service_tables": d7,
    }


def render_deviations(data: dict[str, Any]) -> str:
    header = (
        "# Расхождения «цель минус как есть» единой модели данных; вычисляются, руками не правятся.\n"
        "# Обновить: make -C packages/contracts data-model-deviations.\n"
        "# Общих счётчиков (число таблиц, колонок) здесь нет: они меняются от любой новой колонки\n"
        "# и давали бы конфликт в параллельных PR; их печатает --report.\n"
        "# Эта проверка сверяет «записано = вычислено»; рост расхождений ловят счётчики-храповики `dm-…`\n"
        "# в scripts/ratchets (читают counts.deviations отсюда): python scripts/ratchets/check.py.\n"
    )
    committed = {k: v for k, v in data.items() if not k.startswith("_")}
    return header + yaml.safe_dump(committed, sort_keys=False, allow_unicode=True, width=140)


def reconcile_with_summary(as_is: dict[str, Any]) -> list[str]:
    """Числа модели сходятся со summary.json реестра as-is."""
    summary = json.loads((AS_IS / "summary.json").read_text(encoding="utf-8"))["total"]
    tables = as_is["tables"]
    real = sum(1 for t in tables.values() if t["kind"] != "view")
    views = len(tables) - real
    columns = sum(len(t["columns"]) for t in tables.values())
    problems = []
    for label, got, want in (
        ("tables", real, summary["tables"]),
        ("views", views, summary["views"]),
        ("columns", columns, summary["columns"]),
    ):
        if got != want:
            problems.append(
                f"as-is: {label} {got} в реестрах и {want} в summary.json: "
                "выполните make -C packages/contracts data-model-summary"
            )
    return problems


def run_checks() -> tuple[list[str], dict[str, Any] | None]:
    model = load_model()
    as_is = load_as_is()
    errors = reconcile_with_summary(as_is) + validate(model, as_is)
    if errors:
        return errors, None
    return [], build_deviations(model, as_is)


def main() -> int:
    errors, deviations = run_checks()
    target = DATA_MODEL / "deviations.yaml"
    if errors or deviations is None:
        print("data model: красный")
        for line in errors:
            print(f"  - {line}")
        return 1
    report = deviations["_report"]
    if "--report" in sys.argv:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0
    text = render_deviations(deviations)
    if "--write" in sys.argv:
        target.write_text(text, encoding="utf-8")
        print(f"data model: wrote {target}")
        return 0
    if not target.exists() or target.read_text(encoding="utf-8") != text:
        print(f"data model: deviations.yaml устарел: {STALE_HINT}")
        return 1
    counts = report["model"]
    print(
        f"data model: ok — {counts['areas']} областей, {counts['entities']} сущностей, "
        f"{counts['tables_assigned_to_entities'] + counts['tables_service']} таблиц отнесено "
        f"из {report['as_is']['tables']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
