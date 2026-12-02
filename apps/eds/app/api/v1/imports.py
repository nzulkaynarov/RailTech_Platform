"""Реестр импортов: `/api/v1/imports…` (eds.yaml, тег `imports`; ADR-0034); правила — `services/imports.py`."""

import datetime as dt
import uuid
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from rt_bus.sqlalchemy import AsyncBus
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_bus, get_session, get_storage, require_permission
from app.api.v1.files import SizeGuardRoute, read_limited
from app.errors import invalid_fields, not_found
from app.models import Employee
from app.schemas.imports import (
    Import,
    ImportCounts,
    ImportPage,
    ImportReread,
    ImportState,
    ImportUpdate,
    SourceKind,
    TypeCode,
)
from app.schemas.pagination import Cursor, Limit
from app.security.permissions import EdsPermission as P
from app.services import files, imports
from app.services.storage import ObjectStorage

router = APIRouter(prefix="/api/v1", tags=["imports"])
upload_router = APIRouter(prefix="/api/v1", tags=["imports"], route_class=SizeGuardRoute)

# Возможность «Импорт» (ADR-0033, строка словаря `import`): регистрировать и вести свой импорт. Чтение архива целиком —
# `letters.read` либо «Импорт» вместе с `registry.read`; остальные видят только свои импорты — и без
# возможности «Импорт»: автор видит своё
# (ADR-0034), правило одно — `services.imports.visible_to`. Состояния, подтверждённый тип и ссылки на
# созданное ставит EDS по событиям ERP (ADR-0034 §4), публичного пути записи у них нет.
Reader = Annotated[Employee, Depends(require_permission())]
# Автор своего импорта прежнего входа (IMP-OWN): регистрирует и отменяет его и без возможности «Импорт» — границу
# проверяет `services.imports` (источник `legacy:price|legacy:request`, только свой, только отмена).
Author = Annotated[Employee, Depends(require_permission())]
# Читать заново и выбирать тип — возможность «Импорт»: автору импорта реестра, а не прежнего входа.
Manager = Annotated[Employee, Depends(require_permission(P.IMPORTS_MANAGE))]
Session = Annotated[AsyncSession, Depends(get_session)]
Bus = Annotated[AsyncBus, Depends(get_bus)]
Storage = Annotated[ObjectStorage, Depends(get_storage)]


@upload_router.post("/imports", response_model=Import, status_code=201, operation_id="registerImport")
async def register_import(
    employee: Author,
    session: Session,
    bus: Bus,
    storage: Storage,
    response: Response,
    file: Annotated[UploadFile | None, File()] = None,
    text: Annotated[str | None, Form(max_length=1_000_000)] = None,
    import_id: Annotated[uuid.UUID | None, Form()] = None,
    type_hint: Annotated[TypeCode | None, Form()] = None,
    source_kind: Annotated[SourceKind, Form()] = "platform",
    source_ref: Annotated[str | None, Form(max_length=128)] = None,
) -> Any:
    if (file is None) == (text is None):
        raise invalid_fields("Нужен файл или текст — одно из двух.", file="file_or_text")
    if file is not None:
        source = imports.Source(file.filename or "", file.content_type or "", await read_limited(file))
    else:
        source = imports.Source("text.txt", imports.TEXT_TYPE, (text or "").encode(), is_text=True)
    async with session.begin():
        result, created = await imports.register(
            session,
            bus,
            storage,
            employee,
            source,
            import_id=import_id,
            type_hint=type_hint,
            source_kind=source_kind,
            source_ref=source_ref,
        )
    if not created:
        response.status_code = 200
    return result


@router.get("/imports", response_model=ImportPage, operation_id="listImports")
async def list_imports(
    employee: Reader,
    session: Session,
    state: Annotated[list[ImportState] | None, Query()] = None,
    type_code: Annotated[TypeCode | None, Query(alias="type")] = None,
    source: Annotated[SourceKind | None, Query()] = None,
    author: Annotated[int | None, Query(ge=1)] = None,
    since: Annotated[dt.date | None, Query()] = None,
    until: Annotated[dt.date | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> Any:
    filters = imports.Filters(list(state or []), type_code, source, author, since, until, q)
    return await imports.list_page(session, employee, filters, cursor=cursor, limit=limit)


@router.get("/imports/counts", response_model=ImportCounts, operation_id="getImportCounts")
async def get_import_counts(employee: Reader, session: Session) -> Any:
    return await imports.counts(session, employee)


@router.get("/imports/{import_id}", response_model=Import, operation_id="getImport")
async def get_import(import_id: uuid.UUID, employee: Reader, session: Session) -> Any:
    row = await imports.load_visible(session, employee, import_id)
    return await imports.read(session, row)


@router.patch("/imports/{import_id}", response_model=Import, operation_id="updateImport")
async def update_import(import_id: uuid.UUID, body: ImportUpdate, employee: Author, session: Session) -> Any:
    async with session.begin():
        return await imports.update(session, employee, import_id, body)


@router.post("/imports/{import_id}/reread", response_model=Import, operation_id="rereadImport")
async def reread_import(import_id: uuid.UUID, body: ImportReread, employee: Manager, session: Session, bus: Bus) -> Any:
    async with session.begin():
        return await imports.reread(session, bus, employee, import_id, body)


@router.get("/imports/{import_id}/source", operation_id="downloadImportSource", response_class=StreamingResponse)
async def download_import_source(
    import_id: uuid.UUID, employee: Reader, session: Session, storage: Storage
) -> StreamingResponse:
    """Исходный файл импорта: автор и читающие архив (`imports.visible_to`); общий путь `/files/{id}` автору без прав
    EDS закрыт, поэтому свой исходный файл отдаётся здесь, по тому же правилу видимости."""
    row = await imports.load_visible(session, employee, import_id)
    detail = await imports.read(session, row)
    ref = detail.file or (detail.parts[0].file if detail.parts else None)
    if ref is None:
        raise not_found("У импорта нет файла.")
    found = await files.get_version(session, ref.id, None)
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(found.name)}",
        "ETag": f'"{found.sha256}"',
        "Content-Length": str(found.size),
        "X-Content-Type-Options": "nosniff",
    }
    return StreamingResponse(storage.stream(found.s3_key), media_type=found.content_type, headers=headers)
