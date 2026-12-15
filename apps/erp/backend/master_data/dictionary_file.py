"""Справочники файлом через окно «Импорт» (ADR-0034, программа IMPORT; решение владельца 2026-11-11).

Шаблон — выгрузка самого списка: `code`, `name_ru`, `name_uz`, `name_en`, `active`, затем поля вида (`columns`). Одно
описание вида — `Spec` из `dictionaries.py`: по нему читается файл, строятся столбцы окна и проверяются значения.
Проверка (`plan`) ничего не пишет: что добавится, изменится, не изменится и где ошибка, у изменений — «было → стало».
Запись (`write`) применяет ровно проверенные строки обычными действиями справочника в одной транзакции, и у каждого
записанного поля в журнал происхождения (`core.FieldOrigin`) ложится номер импорта.

Ключ — код (регистр не важен): есть и найден — строка меняется; пусто — создаётся (код даёт ERP). У списков, где код
задаёт человек (`codes = given`), новый код — новая строка с этим кодом, пустой код — ошибка. У списков, где код выдаёт
ERP, строка без кода, чьё название (и родитель) уже есть в списке, — та же строка, а не вторая: повторная загрузка того же
файла дубликатов не плодит. Пустая ячейка у существующей строки значение не меняет; удалять файлом нельзя.
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import models, transaction
from openpyxl import load_workbook

from . import dictionaries as svc

MAX_FILE_BYTES = 1024 * 1024
MAX_ROWS = 2000
MAX_NAME = 120
BASE_COLUMNS = ("code", "name_ru", "name_uz", "name_en", "active")
_TRUE = {"1", "true", "yes", "y", "да", "д", "ha", "+", "x"}
_FALSE = {"0", "false", "no", "n", "нет", "н", "yo'q", "yoʻq", "yo‘q", "-"}
LANGS = ("ru", "uz", "en")


class FileProblemError(Exception):
    """Файл целиком не читается: формат, размер, шапка."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


@dataclass
class DictionaryRowPlan:
    line: int
    code: str | None
    name: str
    action: str  # add | update | unchanged | error
    changes: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    create: dict[str, Any] | None = None
    patch: dict[str, Any] | None = None

    def view(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "code": self.code,
            "name": self.name,
            "action": self.action,
            "changes": self.changes,
            "errors": self.errors,
        }


def columns(spec: svc.Spec) -> list[str]:
    """Столбцы файла и окна проверки — одно описание вида."""
    return [*BASE_COLUMNS, *(a.key for a in spec.attrs)]


def column_names(spec: svc.Spec) -> list[dict[str, Any]]:
    """Столбцы окна: ключ и название поля вида (`None` — у общих столбцов, их названия — слова интерфейса)."""
    return [{"key": key, "name": None} for key in BASE_COLUMNS] + [
        {"key": a.key, "name": svc._names(a.name)} for a in spec.attrs
    ]


# --- чтение файла --------------------------------------------------------------------------------


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def read(raw: bytes) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Шапка и строки `(номер строки файла, {столбец: текст})`; пустые строки пропускаются."""
    if not raw:
        raise FileProblemError("empty_file")
    if len(raw) > MAX_FILE_BYTES:
        raise FileProblemError("file_too_large")
    table: list[list[str]]
    if raw[:2] == b"PK":
        try:
            book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
            raise FileProblemError("unreadable_file") from exc
        table = [[_text(v) for v in row] for row in book.worksheets[0].iter_rows(values_only=True)]
        book.close()
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise FileProblemError("not_utf8") from exc
        sample = text[:4096]
        delimiter = ";" if sample.count(";") >= sample.count(",") else ","
        table = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    indexed = [(number, row) for number, row in enumerate(table, start=1) if any(cell for cell in row)]
    if not indexed:
        raise FileProblemError("empty_file")
    header = [cell.strip().lower() for cell in indexed[0][1]]
    body = indexed[1:]
    if len(body) > MAX_ROWS:
        raise FileProblemError("too_many_rows", str(MAX_ROWS))
    rows = [
        (number, {name: (row[i] if i < len(row) else "") for i, name in enumerate(header) if name})
        for number, row in body
    ]
    return header, rows


def check_header(spec: svc.Spec, header: list[str]) -> None:
    missing = [c for c in ("code", "name_ru") if c not in header]
    if missing:
        raise FileProblemError("missing_columns", ", ".join(missing))
    known = set(columns(spec))
    extra = [c for c in header if c and c not in known]
    if extra:
        raise FileProblemError("unknown_columns", ", ".join(extra))


# --- проверка строк ------------------------------------------------------------------------------


def _flag(text: str) -> bool:
    value = text.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(value)


def _attr(attr: svc.Attr, text: str) -> Any:
    if attr.type == "boolean":
        return _flag(text)
    if attr.type == "decimal":
        try:
            amount = Decimal(text.replace(" ", "").replace(",", "."))
        except InvalidOperation as exc:
            raise ValueError(text) from exc
        if not amount.is_finite():
            raise ValueError(text)
        return str(amount)
    if attr.type == "choice" and text not in {value for value, _names in attr.options}:
        raise ValueError(text)
    if len(text) > attr.max_length:
        raise ValueError(text)
    return text


def _same(attr: svc.Attr, old: Any, new: Any) -> bool:
    """Десятичные сравниваются числом: `12.00` в базе и `12` в файле — одно значение."""
    if attr.type == "decimal" and old not in (None, "") and new not in (None, ""):
        try:
            return Decimal(str(old)) == Decimal(str(new))
        except InvalidOperation:
            return False
    return old == new


def _name_key(text: str) -> str:
    return svc._name_key(text)


def _same_item_key(spec: svc.Spec, name_ru: str, values: dict[str, Any], item: dict[str, Any]) -> bool:
    """Строка без кода — та же запись, что уже есть: название совпало, а у списков с родителем — и родитель."""
    if _name_key(item["name"]["ru"]) != _name_key(name_ru):
        return False
    if "parent" in {a.key for a in spec.attrs}:
        return str(values.get("parent", item["attrs"].get("parent", ""))) == str(item["attrs"].get("parent", ""))
    return True


def plan(
    spec: svc.Spec, items: list[dict[str, Any]], header: list[str], rows: list[tuple[int, dict[str, str]]]
) -> list[DictionaryRowPlan]:
    check_header(spec, header)
    given = spec.codes == "given"
    existing = {str(item["code"]).lower(): item for item in items}
    attrs = {a.key: a for a in spec.attrs}
    seen: set[str] = set()
    plans: list[DictionaryRowPlan] = []
    for line, row in rows:
        raw_code = row.get("code", "").strip()
        code = raw_code.lower() or None
        names = {lang: row.get(f"name_{lang}", "").strip() for lang in LANGS}
        result = DictionaryRowPlan(line=line, code=raw_code or None, name=names["ru"], action="error")
        errors = result.errors

        def fail(key: str, reason: str, errors: list[dict[str, str]] = errors) -> None:
            errors.append({"field": key, "reason": reason})

        values: dict[str, Any] = {}
        for key, attr in attrs.items():
            text = row.get(key, "").strip()
            if text:
                try:
                    values[key] = _attr(attr, text)
                except ValueError:
                    fail(key, "invalid")
        active: bool | None = None
        if row.get("active", "").strip():
            try:
                active = _flag(row["active"])
            except ValueError:
                fail("active", "invalid")
        if any(len(n) > MAX_NAME for n in names.values()):
            fail("name", "too_long")
        if code is not None and code in seen:
            fail("code", "duplicate")
        if code is not None:
            seen.add(code)
        current = existing.get(code) if code else None
        if code is not None and current is None and not given:
            fail("code", "unknown")
        if code is None and given:
            fail("code", "required")
        if code is None and not given and names["ru"] and not errors:
            # повторная загрузка того же файла: строка без кода — уже заведённая запись, а не новая
            current = next((i for i in items if _same_item_key(spec, names["ru"], values, i)), None)
        if current is None and not names["ru"]:
            fail("name_ru", "required")
        if current is None and given and code is not None and not errors:
            try:
                svc._code(spec, raw_code)
            except svc.DictionaryError:
                fail("code", "invalid")
        if errors:
            plans.append(result)
            continue
        if current is None:
            result.action = "add"
            result.create = {"name": names, "attrs": values}
            if given:
                result.create["code"] = raw_code
            if active is not None:
                result.create["active"] = active
            result.changes = [{"field": f"name_{lang}", "before": None, "after": n} for lang, n in names.items() if n]
            result.changes += [{"field": key, "before": None, "after": value} for key, value in values.items()]
            plans.append(result)
            continue
        result.code = str(current["code"])
        old = current["name"]
        name = {lang: names[lang] or old[lang] for lang in LANGS}
        patch: dict[str, Any] = {}
        changes: list[dict[str, Any]] = []
        for lang in LANGS:
            if name[lang] != old[lang]:
                changes.append({"field": f"name_{lang}", "before": old[lang], "after": name[lang]})
        if changes:
            patch["name"] = name
        changed_attrs = {k: v for k, v in values.items() if not _same(attrs[k], current["attrs"].get(k), v)}
        if changed_attrs:
            patch["attrs"] = changed_attrs
            changes += [{"field": k, "before": current["attrs"].get(k), "after": v} for k, v in changed_attrs.items()]
        if active is not None and active != current["active"]:
            patch["active"] = active
            changes.append({"field": "active", "before": current["active"], "after": active})
        result.name = name["ru"]
        result.changes = changes
        result.action = "update" if patch else "unchanged"
        result.patch = patch or None
        plans.append(result)
    return plans


def report(kind: str, plans: list[DictionaryRowPlan]) -> dict[str, Any]:
    """Итог проверки и записи: числа и строки «было → стало» (строки без изменений не перечисляются)."""
    return {
        "kind": kind,
        "added": sum(1 for p in plans if p.action == "add"),
        "updated": sum(1 for p in plans if p.action == "update"),
        "unchanged": sum(1 for p in plans if p.action == "unchanged"),
        "failed": sum(1 for p in plans if p.action == "error"),
        "rows": [p.view() for p in plans if p.action != "unchanged"],
    }


def plan_for(spec: svc.Spec, file_rows: list[dict[str, Any]]) -> list[DictionaryRowPlan]:
    """План по строкам черновика импорта (`values` — как в файле, `line` — номер строки файла)."""
    header = list(BASE_COLUMNS)
    seen = set(header)
    for row in file_rows:
        for key in row["values"]:
            if key not in seen and key in {a.key for a in spec.attrs}:
                seen.add(key)
                header.append(key)
    items = svc.items(spec.kind, include_hidden=True)["items"]
    return plan(
        spec, items, header, [(row["line"], {k: str(v) for k, v in row["values"].items()}) for row in file_rows]
    )


# --- запись --------------------------------------------------------------------------------------


class ApplyError(Exception):
    """Запись остановлена: строка отклонена доменом, ничего не записано (транзакция откатана)."""

    def __init__(self, line: int, reason: str, field_name: str = "name") -> None:
        super().__init__(reason)
        self.line, self.reason, self.field = line, reason, field_name


def _row_of(spec: svc.Spec, code: str) -> models.Model:
    return spec.model.objects.get(**svc._by_key(spec, code))


def _journal(spec: svc.Spec, plan_row: DictionaryRowPlan, code: str, origin, author) -> None:
    from core.models.provenance import FieldHow, FieldOrigin

    record = _row_of(spec, code)
    FieldOrigin.objects.bulk_create(
        FieldOrigin(
            record_type=record._meta.label_lower,
            record_id=str(record.pk),
            field=change["field"],
            value=change["after"],
            previous_value=change["before"],
            how=FieldHow.DOCUMENT,
            origin_kind=str(origin.kind),
            origin_ref=dict(origin.ref),
            author_kind=str(author.kind),
            author_ref=author.ref,
        )
        for change in plan_row.changes
    )


@transaction.atomic
def write(spec: svc.Spec, plans: list[DictionaryRowPlan], *, import_id, user) -> None:
    """Записать проверенные строки; отказ домена в любой строке откатывает всё (`ApplyError`)."""
    from core.provenance import Author, Origin

    origin, author = Origin.imported(import_id), Author.employee(user)
    for item in plans:
        try:
            if item.action == "add" and item.create is not None:
                created = svc.create(spec.kind, item.create)
                item.code = str(created["code"])
                _journal(spec, item, item.code, origin, author)
            elif item.action == "update" and item.patch is not None and item.code:
                svc.update(spec.kind, item.code, item.patch)
                _journal(spec, item, item.code, origin, author)
        except svc.DictionaryError as exc:
            fields = exc.details.get("fields") if isinstance(exc.details, dict) else None
            first = next(iter(fields), "name") if isinstance(fields, dict | list) and fields else "name"
            reason = str(exc.details.get("reason") or "rejected") if isinstance(exc.details, dict) else "rejected"
            raise ApplyError(item.line, reason, str(first)) from exc
