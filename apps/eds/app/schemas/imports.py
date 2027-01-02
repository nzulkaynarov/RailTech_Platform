"""Схемы реестра импортов (eds.yaml, тег `imports`; ADR-0034)."""

import datetime as dt
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas.common import FileRef, PersonRef, Strict

ImportState = Literal["parsing", "awaiting_review", "awaiting_decision", "done", "unreadable", "cancelled"]
SourceKind = Literal["platform", "cabinet", "mail"]
AuthorKind = Literal["employee", "cabinet"]
TypeCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class ImportAuthor(BaseModel):
    kind: AuthorKind
    ref: int
    person: PersonRef | None = None  # для сотрудника — имя из проекции


class ImportDuplicate(BaseModel):
    """Прежний импорт с тем же файлом от того же источника: подсказка «открыть прежний», новый не блокируется."""

    import_id: uuid.UUID
    number: str


class ImportPart(BaseModel):
    number: str  # номер импорта с окончанием `/1`, `/2`…
    position: int
    file: FileRef


class ImportLink(BaseModel):
    domain: Literal["erp", "crm", "eds"]
    record_type: str
    record_id: str
    count: int
    label: str | None = None  # название записи для показа; нет у прежних ссылок и у строки «ещё N»
    parent_ref: str | None = None  # где открывается: карточка каталога для цены, номер заявки для строки


class ImportListItem(BaseModel):
    import_id: uuid.UUID
    number: str
    file: FileRef | None
    type_code: str | None
    type_confirmed: bool
    state: ImportState
    unread_reason: str | None
    source_kind: SourceKind
    source_ref: str | None
    author: ImportAuthor
    created_at: dt.datetime
    updated_at: dt.datetime
    links: list[ImportLink]  # что создано по импорту: в архиве — колонка «Создано»


class Import(ImportListItem):
    parts: list[ImportPart]
    duplicate_of: ImportDuplicate | None = None


class ImportPage(BaseModel):
    items: list[ImportListItem]
    next_cursor: str | None


class ImportCounts(BaseModel):
    """Числа над архивом: «Все», «Ждут проверки», «Мои», «От партнёров», «Не прочитаны» — по правилам видимости."""

    all: int
    waiting: int  # ждёт проверки сотрудника или его решения (из Кабинета)
    mine: int
    mine_waiting: int  # own imports waiting for the check
    partners: int
    unread: int


class ImportUpdate(Strict):
    """Что может сотрудник: отменить свой импорт и поправить подсказку типа. Явный `null` — 422, не запись в столбец."""

    state: Literal["cancelled"] = None  # type: ignore[assignment]
    type_code: TypeCode = None  # type: ignore[assignment]


class ImportReread(Strict):
    """Выбрать тип одним нажатием или прочитать заново (без `type_code` — с прежней подсказкой). Явный `null` — 422."""

    type_code: TypeCode = None  # type: ignore[assignment]


class ImportLinkIn(Strict):
    domain: Literal["erp", "crm", "eds"]
    record_type: Annotated[str, Field(min_length=1, max_length=64)]
    record_id: Annotated[str, Field(min_length=1, max_length=64)]
    count: Annotated[int, Field(ge=1)] = 1
    label: Annotated[str, Field(max_length=200)] | None = None
    parent_ref: Annotated[str, Field(max_length=64)] | None = None
