"""Реестр импортов EDS (ADR-0034 §1–2, ИМП-1а): регистрация файла или текста, номер, исходный файл, события, ссылки.

Регистрация — одна транзакция: номер из сервиса нумерации (вид `import`), запись импорта, файл-источник первой версией
(владелец — импорт, `files.import_id`) и событие `eds.import.registered` в outbox. Повтор с тем же `import_id`
возвращает прежнюю запись, а не вторую. Тот же файл от того же источника — подсказка о прежнем импорте, не запрет.
`import_id` постоянен: перенумерация меняет только номер; связи, события и ссылки держатся за `import_id`.
"""

import datetime as dt
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy import ColumnElement, Select, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import clock
from app.db import advisory_xact_lock
from app.errors import conflict, forbidden_reason, invalid_fields, not_found
from app.models import Employee, FileVersion, Import, ImportLink, ImportPart, StoredFile
from app.schemas import imports as schema
from app.schemas.pagination import decode_cursor
from app.security.permissions import EdsPermission as P
from app.services import access, events, files, journal, numbering, paging
from app.services.numbering import NumberKind
from app.services.people import Directory, load_directory
from app.services.storage import ObjectStorage

FINAL_STATES = frozenset({"done", "cancelled"})
#: `record_id` строки «ещё N» у ссылок импорта: записи, не вошедшие в усечённый список события `erp.import.applied`.
REST_ID = "rest"
WAITING_STATES = ("awaiting_review", "awaiting_decision")
TEXT_TYPE = "text/plain"
MAX_TEXT = files.MAX_BYTES


@dataclass(frozen=True)
class Source:
    """Что загружено: файл (`name`, `content_type`, `data`) или вставленный текст (`data`, `.txt`)."""

    name: str
    content_type: str
    data: bytes
    is_text: bool = False


def is_legacy_source(source_ref: str | None) -> bool:
    """Импорт прежнего входа Платформы («Загрузить прайс», «Разобрать заявку»): ключ источника `legacy:…`."""
    return source_ref is not None and source_ref.startswith("legacy:")


LEGACY_REFS = frozenset({"legacy:price", "legacy:request"})
#: «Разобрать заявку» называет заявку: `legacy:request:<номер расчёта>` — по нему карточка
#: архива ведёт к месту проверки.
#: Номер — непрозрачная строка (нумерация настраиваемая, по смыслу не разбирается), только ограниченного вида.
LEGACY_REQUEST_REF = re.compile(r"legacy:request:(?!.*\.\.)[A-Za-z0-9_/-][A-Za-z0-9._/-]{0,39}")


def is_registrable_legacy_ref(source_ref: str | None) -> bool:
    """Ключи прежнего входа, которые регистрирует сотрудник без возможности «Импорт»."""
    return source_ref is not None and (
        source_ref in LEGACY_REFS or LEGACY_REQUEST_REF.fullmatch(source_ref) is not None
    )


#: Регистрация «по разделу»: сотрудник без возможности «Импорт» регистрирует импорт типа, на раздел которого у него есть
#: право (прайс — снабжение, заявка — расчёт, справочник — настройки). Право проверяет BFF по одной карте
#: «тип → возможность» и ставит ключ `section:<тип>`; EDS, как и для `legacy:*`, принимает ключ только
#: от платформы и только для названных типов.
SECTION_PREFIX = "section:"
SECTION_TYPES = frozenset({"price_list", "request", "dictionary"})


def is_section_source(source_ref: str | None) -> bool:
    return source_ref is not None and source_ref.startswith(SECTION_PREFIX)


def _may_manage(employee: Employee) -> bool:
    return access.has(employee, P.IMPORTS_MANAGE)


def ensure_can_register(employee: Employee, *, source_kind: str, source_ref: str | None, type_hint: str | None) -> None:
    """Регистрировать импорт может держатель возможности «Импорт»; остальным сотрудникам открыт только импорт прежнего
    входа Платформы («Загрузить прайс», «Разобрать заявку»): так автор без этой возможности получает номер своего
    импорта и видит его в архиве (IMP-OWN). Другой источник или подсказка типа — 403."""
    if _may_manage(employee):
        return
    if source_kind == "platform" and is_registrable_legacy_ref(source_ref) and type_hint is None:
        return
    if source_kind == "platform" and type_hint in SECTION_TYPES and source_ref == f"{SECTION_PREFIX}{type_hint}":
        return
    raise forbidden_reason("imports_manage_required", "Нужна возможность «Импорт».")


def sees_all(employee: Employee) -> bool:
    """Архив целиком — тем, кто читает письма («Входящие»), и держателю возможности «Импорт», читающему реестр;
    остальные видят только свои импорты. Одного права читать реестр документов мало: оно есть почти у всех, а в
    исходных файлах импортов лежат цены поставщиков (ADR-0034: доступ к импорту — возможностью человека)."""
    if access.has(employee, P.LETTERS_READ):
        return True
    return _may_manage(employee) and access.has(employee, P.REGISTRY_READ)


def is_author(employee: Employee, row: Import) -> bool:
    return row.author_kind == "employee" and row.author_ref == employee.crm_user_id


def visible_to(employee: Employee, row: Import) -> bool:
    return is_author(employee, row) or sees_all(employee)


async def load(session: AsyncSession, import_id: uuid.UUID, *, lock: bool = False) -> Import:
    stmt = select(Import).where(Import.id == import_id)
    row = (await session.execute(stmt.with_for_update() if lock else stmt)).scalar_one_or_none()
    if row is None:
        raise not_found("Импорт не найден.")
    return row


async def load_visible(
    session: AsyncSession, employee: Employee, import_id: uuid.UUID, *, lock: bool = False
) -> Import:
    row = await load(session, import_id, lock=lock)
    if not visible_to(employee, row):
        raise not_found("Импорт не найден.")
    return row


async def load_own(session: AsyncSession, employee: Employee, import_id: uuid.UUID, *, lock: bool = False) -> Import:
    """Импорт для записи — только автору: право читать архив не даёт менять чужое.
    Чужой импорт без права читать — 404."""
    row = await load_visible(session, employee, import_id, lock=lock)
    if not is_author(employee, row):
        raise forbidden_reason("not_author", "Менять импорт может только его автор.")
    return row


async def find_duplicate(
    session: AsyncSession, *, sha256: str, source_kind: str, source_ref: str | None, exclude: uuid.UUID
) -> schema.ImportDuplicate | None:
    found = (
        await session.execute(
            select(Import.id, Import.number)
            .join(StoredFile, StoredFile.import_id == Import.id)
            .join(FileVersion, FileVersion.file_id == StoredFile.id)
            .where(
                StoredFile.id.not_in(_part_files()),
                FileVersion.sha256 == sha256,
                FileVersion.version == 1,
                Import.source_kind == source_kind,
                Import.source_ref.is_not_distinct_from(source_ref),
                Import.id != exclude,
            )
            .order_by(Import.created_at.desc())
            .limit(1)
        )
    ).first()
    return None if found is None else schema.ImportDuplicate(import_id=found[0], number=found[1])


def _part_files() -> Select[tuple[uuid.UUID]]:
    """Файлы-части письма: главным файлом импорта они не считаются (им остаётся само письмо)."""
    return select(ImportPart.file_id)


async def _find_part_original(
    session: AsyncSession, sha256: str, importing: uuid.UUID, source_kind: str
) -> tuple[uuid.UUID, FileVersion] | None:
    """Оригинал вложения с тем же sha256 (ADR-0034 §1–2: «дубль по sha256», второй копии не создаётся): часть этого
    же импорта или импорта того же источника. Версия — та, что записана у части (первая)."""
    found = (
        await session.execute(
            select(ImportPart.file_id, ImportPart.file_version)
            .join(Import, Import.id == ImportPart.import_id)
            .join(StoredFile, StoredFile.id == ImportPart.file_id)
            .where(ImportPart.sha256 == sha256, Import.source_kind == source_kind)
            .order_by(StoredFile.created_at, ImportPart.id)
            .limit(1)
        )
    ).first()
    if found is None:
        return None
    return found[0], await files.get_version(session, found[0], found[1])


def _check_source(source: Source) -> tuple[str, str]:
    name = files.clean_name(source.name)
    if source.is_text:
        if not source.data.strip():
            raise invalid_fields("Пустой текст.", text="empty")
        if len(source.data) > MAX_TEXT:
            raise files.too_large()
        return name, TEXT_TYPE
    content_type = files.resolve_content_type(source.content_type, name)
    files.check_content(content_type, source.data)
    return name, content_type


def check_part(source: Source) -> None:
    """Принять ли вложение письма: те же правила, что у файла импорта (тип, содержимое, предел); иначе — ошибка."""
    _check_source(source)


async def _store_file(
    session: AsyncSession,
    storage: ObjectStorage,
    employee: Employee,
    import_id: uuid.UUID,
    source: Source,
    now: dt.datetime,
) -> tuple[StoredFile, FileVersion]:
    """Файл, которым владеет импорт: первая версия в хранилище (`files.import_id`). Главный файл импорта — самый
    ранний по `created_at`: у частей время сдвинуто на их номер (микросекунды), порядок не зависит от случая."""
    name, content_type = _check_source(source)
    stored = StoredFile(id=uuid.uuid4(), created_by=employee.crm_user_id, created_at=now, import_id=import_id)
    session.add(stored)
    await session.flush()
    key = f"files/{stored.id}/v1"
    version = FileVersion(
        file_id=stored.id,
        version=1,
        name=name,
        content_type=content_type,
        size=len(source.data),
        sha256=files.digest(source.data),
        s3_key=key,
        uploaded_by=employee.crm_user_id,
        uploaded_at=now,
    )
    session.add(version)
    await session.flush()
    await storage.put(key, source.data, content_type)
    return stored, version


def _file_payload(file_id: uuid.UUID, version: FileVersion) -> dict[str, object]:
    return {
        "eds_file_id": str(file_id),
        "version": 1,
        "name": version.name,
        "content_type": version.content_type,
        "size": version.size,
        "sha256": version.sha256,
    }


async def register(
    session: AsyncSession,
    bus: AsyncBus,
    storage: ObjectStorage,
    employee: Employee,
    source: Source,
    *,
    import_id: uuid.UUID | None = None,
    type_hint: str | None = None,
    source_kind: str = "platform",
    source_ref: str | None = None,
    parts: Sequence[Source] = (),
) -> tuple[schema.Import, bool]:
    """Зарегистрировать импорт; `(импорт, создан)`. Тот же `import_id` повторно — прежний импорт, `создан = False`.

    `parts` — вложения письма из почты (ИМП-4): у каждой своя запись файла-оригинала (владелец — импорт), номер
    `<номер импорта>/<n>` и ссылка в `import_parts`; главный файл — само письмо."""
    ensure_can_register(employee, source_kind=source_kind, source_ref=source_ref, type_hint=type_hint)
    _check_source(source)
    new_id = import_id or uuid.uuid4()
    # Параллельные повторы одного import_id встают в очередь: второй увидит запись первого, а не получит ошибку ключа.
    await advisory_xact_lock(session, f"import:{new_id}")
    existing = (await session.execute(select(Import).where(Import.id == new_id))).scalar_one_or_none()
    if existing is not None:
        if not visible_to(employee, existing):
            raise not_found("Импорт не найден.")
        return await read(session, existing), False

    now = clock.now()
    row = Import(
        id=new_id,
        number=await numbering.allocate(session, NumberKind.IMPORT, now),
        type_code=type_hint,
        source_kind=source_kind,
        source_ref=source_ref,
        author_kind="employee",
        author_ref=employee.crm_user_id,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.flush()
    stored, version = await _store_file(session, storage, employee, row.id, source, now)
    digest = version.sha256
    part_payload: list[dict[str, object]] = []
    for position, part in enumerate(parts, start=1):
        _check_source(part)
        original = await _find_part_original(session, files.digest(part.data), row.id, source_kind)
        if original is not None:  # тот же файл уже сохранён: часть ссылается на оригинал, второй копии нет
            part_file_id, part_version = original
        else:
            part_stored, part_version = await _store_file(
                session, storage, employee, row.id, part, now + dt.timedelta(microseconds=position)
            )
            part_file_id = part_stored.id
        session.add(
            ImportPart(
                id=uuid.uuid4(),
                import_id=row.id,
                position=position,
                file_id=part_file_id,
                file_version=part_version.version,
                sha256=part_version.sha256,
            )
        )
        await session.flush()
        part_payload.append(
            {
                "position": position,
                "number": f"{row.number}/{position}",
                "file": _file_payload(part_file_id, part_version),
            }
        )
    await session.flush()
    payload: dict[str, object] = {
        "import_id": str(row.id),
        "number": row.number,
        "type_hint": row.type_code,
        "file": _file_payload(stored.id, version),
        "source": {"kind": source_kind, "ref": source_ref},
        "author": {"kind": "employee", "ref": employee.crm_user_id},
    }
    if part_payload:
        payload["parts"] = part_payload
    await events.publish(bus, session, "import.registered", payload, subject=row.id)
    result = await read(session, row)
    result.duplicate_of = await find_duplicate(
        session, sha256=digest, source_kind=source_kind, source_ref=source_ref, exclude=row.id
    )
    return result, True


async def _items(session: AsyncSession, rows: Iterable[Import]) -> list[schema.ImportListItem]:
    rows = list(rows)
    directory = await load_directory(session, (r.author_ref for r in rows if r.author_kind == "employee"))
    ids = [r.id for r in rows]
    versions: dict[uuid.UUID, FileVersion] = {}
    if ids:
        found = await session.execute(
            select(StoredFile.import_id, FileVersion)
            .join(FileVersion, FileVersion.file_id == StoredFile.id)
            .where(StoredFile.import_id.in_(ids), FileVersion.version == 1)
            .order_by(StoredFile.created_at.desc())
        )
        for owner, version in found.all():
            if owner is not None:
                versions[owner] = version  # самый ранний файл импорта остаётся последним в цикле
    uploaders = await load_directory(session, (v.uploaded_by for v in versions.values()))
    links = await _links(session, ids)
    return [_item(r, versions.get(r.id), directory, uploaders, links.get(r.id, [])) for r in rows]


async def _links(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[schema.ImportLink]]:
    """Ссылки на созданное по импортам одним запросом, в порядке создания."""
    found: dict[uuid.UUID, list[schema.ImportLink]] = {}
    if not ids:
        return found
    rows = await session.execute(
        select(ImportLink)
        .where(ImportLink.import_id.in_(ids))
        .order_by(ImportLink.created_at, ImportLink.domain, ImportLink.record_type, ImportLink.record_id)
    )
    for link in rows.scalars():
        found.setdefault(link.import_id, []).append(
            schema.ImportLink(
                domain=link.domain,
                record_type=link.record_type,
                record_id=link.record_id,
                count=link.count,
                label=link.label,
                parent_ref=link.parent_ref,
            )
        )
    return found


def _item(
    row: Import,
    version: FileVersion | None,
    directory: Directory,
    uploaders: Directory,
    links: list[schema.ImportLink],
) -> schema.ImportListItem:
    employee = row.author_kind == "employee"
    return schema.ImportListItem(
        import_id=row.id,
        number=row.number,
        file=None if version is None else files.to_ref(version, uploaders),
        type_code=row.type_code,
        type_confirmed=row.type_confirmed,
        state=row.state,
        unread_reason=row.unread_reason,
        source_kind=row.source_kind,
        source_ref=row.source_ref,
        author=schema.ImportAuthor(
            kind=row.author_kind,
            ref=row.author_ref,
            person=directory.person(row.author_ref) if employee else None,
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        links=links,
    )


async def read(session: AsyncSession, row: Import) -> schema.Import:
    """Импорт с частями и ссылками; `duplicate_of` — только в ответе регистрации."""
    (item,) = await _items(session, [row])
    parts = (
        await session.execute(select(ImportPart).where(ImportPart.import_id == row.id).order_by(ImportPart.position))
    ).scalars()
    refs: list[schema.ImportPart] = []
    for part in parts:
        version = await files.get_version(session, part.file_id, part.file_version)
        directory = await load_directory(session, [version.uploaded_by])
        refs.append(
            schema.ImportPart(
                number=f"{row.number}/{part.position}", position=part.position, file=files.to_ref(version, directory)
            )
        )
    return schema.Import(
        **item.model_dump(),
        parts=refs,
    )


@dataclass(frozen=True)
class Filters:
    states: list[str]
    type_code: str | None = None
    source_kind: str | None = None
    author_ref: int | None = None
    since: dt.date | None = None
    until: dt.date | None = None
    q: str | None = None


def _conditions(employee: Employee, f: Filters) -> list[ColumnElement[bool]]:
    where: list[ColumnElement[bool]] = []
    if not sees_all(employee):
        where.append((Import.author_kind == "employee") & (Import.author_ref == employee.crm_user_id))
    if f.states:
        where.append(Import.state.in_(f.states))
    if f.type_code:
        where.append(Import.type_code == f.type_code)
    if f.source_kind:
        where.append(Import.source_kind == f.source_kind)
    if f.author_ref is not None:
        where.append((Import.author_kind == "employee") & (Import.author_ref == f.author_ref))
    if f.since:
        where.append(Import.created_at >= dt.datetime.combine(f.since, dt.time.min, tzinfo=clock.COMPANY_TZ))
    if f.until:
        where.append(
            Import.created_at
            < dt.datetime.combine(f.until + dt.timedelta(days=1), dt.time.min, tzinfo=clock.COMPANY_TZ)
        )
    if f.q:
        like = f"%{f.q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        by_file = (
            select(StoredFile.import_id)
            .join(FileVersion, FileVersion.file_id == StoredFile.id)
            .where(StoredFile.import_id.is_not(None), FileVersion.name.ilike(like))
        )
        where.append(or_(Import.number.ilike(like), Import.previous_number.ilike(like), Import.id.in_(by_file)))
    return where


async def list_page(
    session: AsyncSession, employee: Employee, filters: Filters, *, cursor: str | None, limit: int
) -> schema.ImportPage:
    stmt = select(Import).where(*_conditions(employee, filters))
    stmt = paging.apply(stmt, Import.created_at, Import.id, decode_cursor(cursor), limit)
    rows = list((await session.execute(stmt)).scalars())
    page, next_cursor = paging.cut(rows, limit, lambda r: r.created_at, lambda r: r.id)
    return schema.ImportPage(items=await _items(session, page), next_cursor=next_cursor)


async def counts(session: AsyncSession, employee: Employee) -> schema.ImportCounts:
    """Числа видов архива одним запросом; видимость — как у списка (`_conditions`)."""
    visible = _conditions(employee, Filters([]))
    mine = (Import.author_kind == "employee") & (Import.author_ref == employee.crm_user_id)

    def count(condition: ColumnElement[bool]) -> ColumnElement[int]:
        return func.count().filter(condition)

    stmt = select(
        func.count(),
        count(Import.state.in_(WAITING_STATES)),
        count(mine),
        count(Import.source_kind == "cabinet"),
        count(Import.state == "unreadable"),
        count(mine & Import.state.in_(WAITING_STATES)),
    ).where(*visible)
    total, waiting, own, partners, unread, own_waiting = (await session.execute(stmt)).one()
    return schema.ImportCounts(
        all=total, waiting=waiting, mine=own, mine_waiting=own_waiting, partners=partners, unread=unread
    )


async def update(
    session: AsyncSession, employee: Employee, import_id: uuid.UUID, data: schema.ImportUpdate
) -> schema.Import:
    """Отмена своего импорта и подсказка типа. Закрытый импорт не меняется; отмена закрыта, если по импорту уже создано
    (есть ссылки), а подтверждённый тип не правится. Остальное состояние выставляет EDS по событиям ERP
    (ADR-0034 §4)."""
    row = await load_own(session, employee, import_id, lock=True)
    changes = data.model_dump(exclude_unset=True)
    # Без возможности «Импорт» автор отменяет только свой импорт прежнего входа (его же создал `ensure_can_register`).
    if not _may_manage(employee) and not (
        (is_legacy_source(row.source_ref) or is_section_source(row.source_ref)) and set(changes) <= {"state"}
    ):
        raise forbidden_reason("imports_manage_required", "Нужна возможность «Импорт».")
    if row.state in FINAL_STATES and changes:
        raise conflict("invalid_state", "Импорт уже закрыт.", state=row.state)
    if "type_code" in changes:
        if row.type_confirmed:
            raise conflict("type_confirmed", "Тип уже подтверждён.")
        row.type_code = changes["type_code"]
    if changes.get("state") == "cancelled":
        used = await session.scalar(select(func.count()).select_from(ImportLink).where(ImportLink.import_id == row.id))
        if used:
            raise conflict("import_in_use", "По импорту уже создано — отмена закрыта.", links=used)
        row.state = "cancelled"
        row.unread_reason = None
    row.updated_at = clock.now()
    await session.flush()
    return await read(session, row)


#: Импорт «Разбирается» дольше этого срока считается зависшим: читать его заново можно (ERP не ответила).
STALE_PARSING = dt.timedelta(minutes=10)
#: Состояния, из которых можно выбрать тип или прочитать заново; «Разбирается» — только зависший.
REREAD_STATES = frozenset({"awaiting_review", "unreadable"})


async def reread(
    session: AsyncSession, bus: AsyncBus, employee: Employee, import_id: uuid.UUID, data: schema.ImportReread
) -> schema.Import:
    """Выход из тупика (ИМП-2, ADR-0034 §1): автор выбрал тип одним нажатием или просит прочитать файл заново.

    Импорт возвращается в «Разбирается», причина сбрасывается, выбранный тип показывается, но не подтверждается (его
    подтверждает только применение), и в той же транзакции публикуется `eds.import.reread_requested` — ERP читает файл
    заново. Только импорт реестра: прежний вход читает свой экран, а импорт, ждущий решения Кабинета, — не наш.
    Повтор того же выбора над уже читающимся импортом — то же состояние без второго события."""
    row = await load_own(session, employee, import_id, lock=True)
    if not _may_manage(employee):
        raise forbidden_reason("imports_manage_required", "Нужна возможность «Импорт».")
    chosen = data.model_dump(exclude_unset=True).get("type_code")
    if is_legacy_source(row.source_ref) or row.state in FINAL_STATES or row.state == "awaiting_decision":
        raise conflict(
            "invalid_state", "Этот импорт заново не читается.", state=row.state
        )  # прежний вход, закрытый, Кабинет
    if row.type_confirmed and chosen not in (None, row.type_code):
        raise conflict("type_confirmed", "Тип уже подтверждён.")
    used = await session.scalar(select(func.count()).select_from(ImportLink).where(ImportLink.import_id == row.id))
    if used:
        raise conflict("import_in_use", "По импорту уже создано — читать заново нельзя.", links=used)
    if row.state == "awaiting_review" and chosen in (None, row.type_code):
        # Уже прочитано с этим типом (строки есть: импорт без строк не ждёт проверки): второе чтение — второй платный
        # вызов модели с тем же результатом. Сменить тип можно, перечитать с тем же — нет.
        raise conflict("already_read", "Файл уже прочитан с этим типом.", type_code=row.type_code)
    now = clock.now()
    if row.state == "parsing":
        # Повтор того же нажатия над уже запущенным чтением — не второе событие; зависшее чтение запускается снова.
        if chosen in (None, row.type_code) and now - row.updated_at < STALE_PARSING:
            return await read(session, row)
    elif row.state not in REREAD_STATES:
        raise conflict("invalid_state", "Этот импорт заново не читается.", state=row.state)
    if chosen is not None:
        row.type_code = chosen
    row.state, row.unread_reason, row.updated_at = "parsing", None, now
    await session.flush()
    await events.publish(
        bus, session, "import.reread_requested", {"import_id": str(row.id), "type_code": chosen}, subject=row.id
    )
    return await read(session, row)


#: Состояния, из которых итог чтения ERP ещё применим: закрытый и ждущий решения Кабинета импорт не трогаем.
PARSE_TARGETS = frozenset({"parsing", "awaiting_review", "unreadable"})
#: Состояния, в которых импорт прежнего входа ещё принимает итог применения: открытый или уже применённый (повтор
#: «Применить» того же файла); отменённый и ждущий решения Кабинета — нет.
APPLY_TARGETS = frozenset({"parsing", "awaiting_review", "unreadable", "done"})


def _legacy_of_author(row: Import, author_ref: int | None) -> bool:
    """Импорт прежнего входа, и итог пришёл от его автора. ERP сообщает автора запроса; без него (или чужой) итог не
    применяется: `import_id` в запросе к ERP задаёт клиент, а реестр ему не верит."""
    return (
        is_legacy_source(row.source_ref)
        and row.author_kind == "employee"
        and author_ref is not None
        and row.author_ref == author_ref
    )


def _by_author(row: Import, author_ref: int | None) -> bool:
    """Итог применения принимается от автора импорта любого входа сотрудника (прежние кнопки, окно «Импорт», почта).
    ERP называет автором того, кого знает по своей записи: у импорта реестра — автора черновика, у прежнего входа —
    применившего. Применить чужой черновик (снабжение) вправе тот, кому ERP это разрешила; подмена `import_id` в
    другом запросе к ERP автором не станет. Кабинет и ждущий решения импорт сюда не попадают."""
    return row.author_kind == "employee" and author_ref is not None and row.author_ref == author_ref


async def apply_parsed(
    session: AsyncSession,
    import_id: uuid.UUID,
    *,
    state: str,
    proposed_type_code: str | None,
    reason: str | None,
    author_ref: int | None = None,
) -> bool:
    """Итог чтения файла из ERP (`erp.import.parsed`): состояние «Ждёт проверки» или «Не прочитан» (с причиной) и
    проекция типа. Тип лишь предложен: `type_confirmed` не ставится, подтверждённый тип не затирается. Повтор того же
    события даёт то же состояние; закрытый или отменённый импорт не меняется. Неизвестный `import_id` — `False`
    (регистрация и итог идут из разных баз, но итог без записи реестра применять некуда, повтор его не оживит)."""
    row = (await session.execute(select(Import).where(Import.id == import_id).with_for_update())).scalar_one_or_none()
    if row is None or row.state not in PARSE_TARGETS:
        return False
    # Импорт прежнего входа читает запрос сотрудника, а не фоновое задание по событию: итог принимается от автора.
    if is_legacy_source(row.source_ref):
        if not _legacy_of_author(row, author_ref):
            return False
    elif author_ref is not None:
        # Итог с автором даёт только запрос сотрудника прежнего входа; для почты, Кабинета и реестра его присылает
        # разбор ERP без автора. Автор у такого импорта — подмена (`import_id` в запросе к ERP задаёт клиент).
        return False
    row.state = state
    row.unread_reason = reason if state == "unreadable" else None
    if not row.type_confirmed:
        if proposed_type_code:
            row.type_code = proposed_type_code
        elif reason == "type_unknown":  # чтение не подтвердило подсказку точки входа: в реестре тип не назван
            row.type_code = None
    row.updated_at = clock.now()
    await session.flush()
    return True


async def add_link(session: AsyncSession, import_id: uuid.UUID, data: schema.ImportLinkIn) -> None:
    """Записать, что создано по импорту. Повтор той же записи обновляет число, а не добавляет вторую строку."""
    await session.execute(
        insert(ImportLink)
        .values(id=uuid.uuid4(), import_id=import_id, created_at=clock.now(), **data.model_dump())
        .on_conflict_do_update(
            index_elements=[ImportLink.import_id, ImportLink.domain, ImportLink.record_type, ImportLink.record_id],
            set_={"count": data.count, "label": data.label, "parent_ref": data.parent_ref},
        )
    )


async def apply_applied(
    session: AsyncSession,
    import_id: uuid.UUID,
    *,
    author_ref: int | None,
    type_code: str | None,
    records: Iterable[tuple[str, str, str | None, str | None]],
    totals: dict[str, int],
) -> bool:
    """Итог применения из ERP (`erp.import.applied`, ИМП-1б-2): ссылки «Создано», тип, состояние «Завершён».

    `records` — `(вид, идентификатор в ERP, название, где открывается)`; `totals` — сколько записей каждого вида
    затронуто всего. Не вошедшее в список (усечение события) записывается одной строкой «ещё N» (`record_id` = `rest`).
    Ключ ссылки — импорт и запись, поэтому повтор события и повторное применение вторых ссылок не дают, а число и
    название обновляют. Тип подтверждён самим применением. Применяется только к открытому (или уже применённому)
    импорту сотрудника и только когда `author_ref` — его автор: неизвестный, чужой, отменённый и ждущий решения
    Кабинета импорт — `False`, ссылок и «Завершён» он не получает. Единственный путь в
    «Завершён»: «Ждёт проверки» после чтения и после проверки прежнего входа остаётся, пока ничего не применено."""
    row = (await session.execute(select(Import).where(Import.id == import_id).with_for_update())).scalar_one_or_none()
    if row is None or row.state not in APPLY_TARGETS or not _by_author(row, author_ref):
        return False
    listed: dict[str, int] = {}
    for kind, record_id, label, parent_ref in records:
        listed[kind] = listed.get(kind, 0) + 1
        await add_link(
            session,
            import_id,
            schema.ImportLinkIn(
                domain="erp", record_type=kind, record_id=record_id, label=label, parent_ref=parent_ref
            ),
        )
    for kind, total in totals.items():
        if total > listed.get(kind, 0):
            await add_link(
                session,
                import_id,
                schema.ImportLinkIn(
                    domain="erp", record_type=kind, record_id=REST_ID, count=total - listed.get(kind, 0)
                ),
            )
    if type_code:
        row.type_code, row.type_confirmed = type_code, True
    row.state, row.unread_reason = "done", None
    row.updated_at = clock.now()
    await session.flush()
    return True


async def apply_cancelled(
    session: AsyncSession,
    import_id: uuid.UUID,
    *,
    author_ref: int | None,
    cancelled_by: int | None,
    cancelled_at: dt.datetime,
    removed: Sequence[tuple[str, str]],
) -> bool:
    """Отмена из ERP (`erp.import.cancelled`, ADR-0034 §2): ERP удалила неиспользованное созданное. Реестр ставит
    «Отменён», снимает ссылки «Создано» только на удалённые записи `removed` (`(вид, идентификатор)`) и пишет в журнал,
    кто и когда отменил. Ссылки на записи, которые импорт лишь обновил, остаются: они живы. Удалённая запись, не
    названная отдельной ссылкой (усечение итога применения), уменьшает строку «ещё N». Применяется к тем же импортам и
    тем же автором, что и итог применения (`APPLY_TARGETS`, `_by_author`); отменённый, чужой, ждущий решения Кабинета
    и неизвестный импорт — `False`, журнал не дополняется. Повтор события ничего не меняет."""
    row = (await session.execute(select(Import).where(Import.id == import_id).with_for_update())).scalar_one_or_none()
    if row is None or row.state not in APPLY_TARGETS or not _by_author(row, author_ref):
        return False
    per_kind: dict[str, int] = {}
    for kind, record_id in removed:
        found = await session.execute(
            delete(ImportLink)
            .where(
                ImportLink.import_id == import_id,
                ImportLink.domain == "erp",
                ImportLink.record_type == kind,
                ImportLink.record_id == record_id,
            )
            .returning(ImportLink.id)
        )
        if found.first() is None:
            per_kind[kind] = per_kind.get(kind, 0) + 1  # в списке ссылок её не было: она в строке «ещё N»
    for kind, unlisted in per_kind.items():
        rest = (
            await session.execute(
                select(ImportLink).where(
                    ImportLink.import_id == import_id,
                    ImportLink.domain == "erp",
                    ImportLink.record_type == kind,
                    ImportLink.record_id == REST_ID,
                )
            )
        ).scalar_one_or_none()
        if rest is not None:
            if rest.count > unlisted:
                rest.count -= unlisted
            else:
                await session.delete(rest)
    row.state, row.unread_reason = "cancelled", None
    row.updated_at = clock.now()
    await journal.record(
        session,
        "import.created_cancelled",
        by=cancelled_by,
        at=cancelled_at,
        comment=f"{row.number}: удалено созданное по импорту, записей — {len(removed)}",
    )
    return True


async def add_part(session: AsyncSession, import_id: uuid.UUID, file_id: uuid.UUID, version: int) -> ImportPart:
    """Часть импорта: следующий по порядку номер `/N`; файл — ссылка (вложение письма остаётся за письмом)."""
    found = await files.get_version(session, file_id, version)
    last = await session.scalar(select(func.max(ImportPart.position)).where(ImportPart.import_id == import_id))
    part = ImportPart(
        id=uuid.uuid4(),
        import_id=import_id,
        position=(last or 0) + 1,
        file_id=file_id,
        file_version=found.version,
        sha256=found.sha256,
    )
    session.add(part)
    await session.flush()
    return part


async def renumber(session: AsyncSession, import_id: uuid.UUID, new_number: str) -> Import:
    """Сменить номер (шаблон в настройках, перенумерация): `import_id`, связи и части не меняются, прежний хранится."""
    row = await load(session, import_id, lock=True)
    if row.number != new_number:
        row.previous_number = row.number if row.previous_number is None else row.previous_number
        row.number = new_number
        row.updated_at = clock.now()
        await session.flush()
    return row
