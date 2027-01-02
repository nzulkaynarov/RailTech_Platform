"""Реестр импортов (контракт BFF: `/eds/imports…`, ИМП-1г, ADR-0034): формы окна «Импорт» и архива.

EDS владеет реестром, номером и исходным файлом; BFF не решает, а показывает: сотрудник —
`PersonRef` Платформы, файл — без хеша, виды архива («Все», «Ждут проверки», «Мои», «От партнёров»,
«Не прочитаны») превращаются в фильтры EDS. Тип — код проекции справочника ERP как есть: названия
подставляет экран.
"""

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.feeds.models import PersonRef
from app.refusal import RefusalPerson
from app.schemas import initials_of

ImportState = Literal[
    "parsing", "awaiting_review", "awaiting_decision", "done", "unreadable", "cancelled"
]
ImportSource = Literal["platform", "cabinet", "mail"]
ImportView = Literal["all", "waiting", "mine", "mine_waiting", "partners", "unread"]
FINAL_STATES = frozenset({"done", "cancelled"})
#: Читается дольше — зависло: повторить чтение можно (то же число, что у EDS, `STALE_PARSING`).
STALE_PARSING = dt.timedelta(minutes=10)
WAITING = ("awaiting_review", "awaiting_decision")
TypeCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class LegacyImportRef(BaseModel):
    """Импорт, который прежний вход («Загрузить прайс», «Разобрать заявку») завёл в реестре."""

    import_id: uuid.UUID
    number: str


class ImportFile(BaseModel):
    id: uuid.UUID
    name: str
    content_type: str
    size: int
    uploaded_at: dt.datetime


class ImportPart(BaseModel):
    number: str
    position: int
    file: ImportFile


class ImportLink(BaseModel):
    domain: Literal["erp", "crm", "eds"]
    record_type: str
    record_id: str
    count: int
    label: str | None = None
    parent_ref: str | None = None


class ImportDuplicate(BaseModel):
    id: uuid.UUID
    number: str


class ImportRow(BaseModel):
    id: uuid.UUID
    number: str
    file: ImportFile | None
    type_code: str | None
    type_confirmed: bool
    state: ImportState
    #: Код причины «Не прочитан» (file_empty, read_failed… — import.parsed.v1);
    #: текст по коду строит интерфейс
    unread_reason: str | None
    source: ImportSource
    #: Откуда конкретно (имя партнёра, ящик, раздел) — текст источника, если он его назвал
    source_ref: str | None
    #: Кто загрузил; у импорта из Кабинета сотрудника нет — `null`
    author: PersonRef | None
    #: Импорт загрузил сам спросивший
    mine: bool
    created_at: dt.datetime
    updated_at: dt.datetime
    #: Что создано по импорту (колонка «Создано»; чужой домен — идентификатор и тип)
    links: list[ImportLink]


class ImportDetail(ImportRow):
    parts: list[ImportPart]
    #: Отмена открыта: свой, не закрыт, ничего не создано (причину отказа даёт EDS)
    can_cancel: bool
    #: Тип можно выбрать или прочитать файл заново: свой импорт реестра, «Ждёт проверки»,
    #: «Не прочитан»
    #: или читается слишком долго; ничего не создано. Отказ по другой причине даёт EDS
    can_reread: bool
    #: Откроет ли ERP спросившему окно проверки (то же правило `_gate`, что у самого окна):
    #: «Открыть проверку» только при `true`. `null` — ERP не спросили или он не ответил (состояние
    #: без окна проверки, сбой): клиент судит по правам раздела
    can_review: bool | None = None
    #: WAY-OUT-3: кто может разобрать, когда спросившему ERP окно не открывает (имя и должность;
    #: `assign` — права не держит никто, названный может его выдать). `null` — ERP не назвала
    review_who_can: list[RefusalPerson] | None = None
    #: Только в ответе регистрации: тот же файл от того же источника уже импортирован (не запрет)
    duplicate_of: ImportDuplicate | None = None
    #: Номер расчёта, под которым читался «Разбор заявки»: ставит маршрут,
    #: только если расчёт читающему доступен
    request_number: str | None = None


class ImportReread(BaseModel):
    """Тело «Выбрать тип / прочитать заново»: без `type_code` — с прежней подсказкой."""

    model_config = ConfigDict(extra="forbid")
    type_code: TypeCode | None = Field(default=None)


class ImportPage(BaseModel):
    items: list[ImportRow]
    next_cursor: str | None


class ImportCounts(BaseModel):
    all: int
    waiting: int
    mine: int
    mine_waiting: int
    partners: int
    unread: int


def _file(raw: dict[str, Any] | None) -> ImportFile | None:
    if raw is None:
        return None
    return ImportFile(
        id=raw["id"],
        name=raw["name"],
        content_type=raw["content_type"],
        size=raw["size"],
        uploaded_at=raw["uploaded_at"],
    )


def _author(raw: dict[str, Any]) -> PersonRef | None:
    person = raw.get("person")
    if raw.get("kind") != "employee" or not isinstance(person, dict):
        return None
    name = str(person["full_name"])
    return PersonRef(id=str(person["crm_user_id"]), name=name, initials=initials_of(name, ""))


#: Тип импорта прежнего входа: EDS его не знает (ERP тип не присылает),
#: а по ключу источника он ясен.
def _legacy_type(source_ref: str | None) -> str | None:
    if source_ref == "legacy:price":
        return "price_list"
    if source_ref == "legacy:request" or (source_ref or "").startswith("legacy:request:"):
        return "request"
    return None


def to_row(raw: dict[str, Any], me: int) -> ImportRow:
    author = raw["author"]
    type_code = raw.get("type_code") or _legacy_type(raw.get("source_ref"))
    return ImportRow(
        id=raw["import_id"],
        number=raw["number"],
        file=_file(raw.get("file")),
        type_code=type_code,
        type_confirmed=bool(raw.get("type_confirmed")),
        state=raw["state"],
        unread_reason=raw.get("unread_reason"),
        source=raw["source_kind"],
        source_ref=raw.get("source_ref"),
        author=_author(author),
        mine=author.get("kind") == "employee" and author.get("ref") == me,
        created_at=raw["created_at"],
        updated_at=raw["updated_at"],
        links=[ImportLink.model_validate(link) for link in raw.get("links", [])],
    )


def to_detail(
    raw: dict[str, Any], me: int, *, can_register: bool, by_section: bool = False
) -> ImportDetail:
    row = to_row(raw, me)
    duplicate = raw.get("duplicate_of")
    parts = [
        ImportPart(number=p["number"], position=p["position"], file=_file(p["file"]))
        for p in raw.get("parts", [])
    ]
    open_unused = row.mine and row.state not in FINAL_STATES and not row.links
    source_ref = row.source_ref or ""
    stale = row.state == "parsing" and dt.datetime.now(dt.UTC) - row.updated_at >= STALE_PARSING
    rereadable = row.state in ("awaiting_review", "unreadable") or stale
    return ImportDetail(
        **row.model_dump(),
        can_reread=can_register
        and row.mine
        and rereadable
        and not row.links
        and not source_ref.startswith("legacy:"),
        parts=parts,
        # отмена — тем же правом, что и маршрут: «Импорт» либо раздел типа (`by_section`) для
        # своего импорта «по разделу»
        # (свой импорт прежнего входа `legacy:*` автор отменяет и без «Импорта»: EDS это разрешает)
        can_cancel=(can_register or (by_section and source_ref.startswith(("section:", "legacy:"))))
        and open_unused,
        duplicate_of=(
            ImportDuplicate(id=duplicate["import_id"], number=duplicate["number"])
            if isinstance(duplicate, dict)
            else None
        ),
    )


def to_page(raw: dict[str, Any], me: int) -> ImportPage:
    return ImportPage(
        items=[to_row(item, me) for item in raw["items"]], next_cursor=raw.get("next_cursor")
    )


class ImportTypes(BaseModel):
    """Типы и форматы общего окна «Импорт» (`import_types`): `any` — возможность «Импорт» (тогда
    `types` — всё, что обрабатывает окно); без неё — типы своих разделов."""

    model_config = ConfigDict(extra="forbid")
    any: bool
    types: list[TypeCode]
    formats: list[str]
