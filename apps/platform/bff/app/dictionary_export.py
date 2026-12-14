"""Выгрузка справочника файлом — шаблон для загрузки (решение владельца 2026-11-11).

Шаблон — выгрузка самого списка: `code`, `name_ru`, `name_uz`, `name_en`, `active`, затем поля вида.
Загрузка файла — только окном «Импорт» (ADR-0034): файл читает и проверяет ERP.
"""

import csv
import io
from typing import Literal

from openpyxl import Workbook

from app.schemas_dictionaries import AttrValue, Dictionary, DictionaryItem

BASE_COLUMNS = ("code", "name_ru", "name_uz", "name_en", "active")


# --- выгрузка ------------------------------------------------------------------------------------


def columns(dictionary: Dictionary) -> list[str]:
    return [*BASE_COLUMNS, *(a.key for a in dictionary.attrs)]


def _cell(value: AttrValue) -> str | int | bool:
    if value is None:
        return ""
    return value


def export(
    dictionary: Dictionary, items: list[DictionaryItem], fmt: Literal["xlsx", "csv"]
) -> bytes:
    header = columns(dictionary)
    rows: list[list[str | int | bool]] = [
        [
            item.code,
            item.name.ru,
            item.name.uz,
            item.name.en,
            "да" if item.active else "нет",
            *(_cell(item.attrs.get(a.key)) for a in dictionary.attrs),
        ]
        for item in items
    ]
    if fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";")
        writer.writerow(header)
        writer.writerows(rows)
        return ("﻿" + out.getvalue()).encode("utf-8")  # BOM: Excel открывает кириллицу верно
    book = Workbook()
    sheet = book.create_sheet(dictionary.kind[:31], 0)
    del book[book.sheetnames[1]]  # пустой лист по умолчанию
    sheet.title = dictionary.kind[:31]
    sheet.append(header)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
