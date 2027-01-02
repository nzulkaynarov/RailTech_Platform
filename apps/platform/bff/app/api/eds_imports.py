"""EDS · Реестр импортов (контракт BFF: тег `imports`, `/eds/imports…`; ИМП-1г, ADR-0034).

BFF не решает: номер, повтор файла, видимость архива, отмена и её отказ — в EDS (`imports.manage`,
`letters.read`, `registry.read`). Здесь — права раздела каталога, виды архива в фильтры EDS, разбор
multipart (в EDS уходят только `file` или `text`: источник и `import_id` задаёт BFF, а не браузер),
исходный файл потоком.
"""

import re
import uuid
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import StreamingResponse

from app.api.eds_documents import FileStream, _read_limited
from app.deps import Authed, require, require_any
from app.eds_documents import API, EdsProxy, eds_error
from app.errors import PlatformError, backend_unavailable
from app.import_types import (
    IMPORT_FORMATS,
    SECTION_PREFIX,
    TYPE_CAPABILITY,
    can_register_any,
    may_register,
    offered_types,
    registrable_types,
)
from app.rbac import allows
from app.refusal import RefusalPerson, who_can_of
from app.schemas_eds_imports import (
    WAITING,
    ImportCounts,
    ImportDetail,
    ImportPage,
    ImportReread,
    ImportSource,
    ImportTypes,
    ImportView,
    TypeCode,
    to_detail,
    to_page,
)

REQUEST_REF_PREFIX = "legacy:request:"  # тот же ключ, что ставит `eds_legacy_import.source_ref_for`
router = APIRouter(prefix="/eds/imports", tags=["imports"])

# «Импорт» — возможность раздела `eds.inbox.register` (загрузка, отмена); архив — `eds.inbox`.
Importer = Annotated[Authed, Depends(require("eds.inbox.register", "full"))]
# Регистрирует и отменяет свой импорт держатель «Импорта» или тот, у кого полный доступ к разделу
# типа (`import_types`):
# какой тип — проверяет `register_import`, EDS принимает ключ `section:<тип>` (как `legacy:*`).
Registrant = Annotated[
    Authed,
    Depends(
        require_any(
            ("eds.inbox.register", "full"),
            *((resource, "full") for resource in dict.fromkeys(sum(TYPE_CAPABILITY.values(), ()))),
        )
    ),
]
# Читает архив тот, кому он открыт в меню (`MENU.eds.imports`); что видно — решает EDS: весь архив —
# читающим письма и реестр, остальные получают только свои импорты (ADR-0034).
# Загрузка и отмена — по-прежнему `eds.inbox.register`.
Reader = Annotated[
    Authed,
    Depends(
        require_any(
            ("eds.inbox", "read"),
            ("eds.inbox.register", "full"),
            ("erp.stock", "full"),
            ("erp.calc", "full"),
            ("company.settings", "full"),
            ("admin", "full"),
        )
    ),
]
ImportId = Annotated[uuid.UUID, Path(alias="id")]
BASE = f"{API}/imports"
MAX_TEXT_CHARS = 1_000_000

_PART_NAME = re.compile(r'\bname="([^"]*)"')
_PART_FILE = re.compile(r'\bfilename="([^"]*)"')
_BOUNDARY = re.compile(r'boundary=(?:"([^"]+)"|([^;\s]+))', re.IGNORECASE)


def _proxy(authed: Authed) -> EdsProxy:
    return EdsProxy(authed.call)


def _can_register(authed: Authed) -> bool:
    return can_register_any(authed)


def _me(authed: Authed) -> int:
    return int(authed.data.user_id)


def _bad(field: str, reason: str, message: str) -> PlatformError:
    return PlatformError(
        "VALIDATION_FAILED",
        message,
        status_code=422,
        details={"fields": [field], "reason": reason},
    )


def _parse_form(body: bytes, content_type: str) -> tuple[tuple[str, bytes, str] | None, str | None]:
    """Файл и текст из multipart: `((имя, данные, тип) | None, текст | None)`; прочее отброшено."""
    found = _BOUNDARY.search(content_type)
    if found is None:
        raise _bad("file", "multipart_required", "Приложите файл или вставьте текст.")
    delimiter = b"--" + (found.group(1) or found.group(2)).encode()
    file: tuple[str, bytes, str] | None = None
    text: str | None = None
    for chunk in body.split(delimiter)[1:]:
        if chunk.startswith(b"--"):
            break
        head, separator, content = chunk.lstrip(b"\r\n").partition(b"\r\n\r\n")
        if not separator:
            continue
        headers = head.decode("utf-8", "replace")
        content = content.removesuffix(b"\r\n")
        name = _PART_NAME.search(headers)
        if name is None:
            continue
        if name.group(1) == "file":
            filename = _PART_FILE.search(headers)
            kind = re.search(r"content-type:\s*([^\r\n;]+)", headers, re.IGNORECASE)
            file = (
                filename.group(1) if filename else "",
                content,
                kind.group(1).strip() if kind else "application/octet-stream",
            )
        elif name.group(1) == "text":
            text = content.decode("utf-8", "replace")
    return file, text


def _outgoing(
    file: tuple[str, bytes, str] | None, text: str | None, fields: dict[str, str] | None = None
) -> tuple[bytes, str]:
    """Тело multipart для EDS: ровно одно из `file` и `text`; `fields` — источник прежнего входа."""
    if (file is None) == (text is None):
        raise _bad("file", "file_or_text", "Нужен файл или текст — одно из двух.")
    if text is not None and len(text) > MAX_TEXT_CHARS:
        raise _bad("text", "text_too_long", "Текст слишком длинный.")
    parts: dict[str, Any] = {"file": file} if file is not None else {"text": (None, text)}
    request = httpx.Request("POST", "http://eds.invalid/", data=fields or None, files=parts)
    return request.read(), request.headers["content-type"]


@router.post("", response_model=ImportDetail, status_code=201, operation_id="registerEdsImport")
async def register_import(
    request: Request,
    response: Response,
    authed: Registrant,
    type_code: Annotated[TypeCode | None, Query(alias="type")] = None,
) -> ImportDetail:
    if not may_register(authed, type_code):
        raise PlatformError(
            "FORBIDDEN",
            "Этот тип документа вам регистрировать нельзя.",
            status_code=403,
            details={"restricted": "import_type"},
        )
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        raise _bad("file", "multipart_required", "Приложите файл или вставьте текст.")
    file, text = _parse_form(await _read_limited(request), content_type)
    fields: dict[str, str] = {"type_hint": type_code} if type_code else {}
    if type_code and not can_register_any(authed):
        fields.update(source_kind="platform", source_ref=f"{SECTION_PREFIX}{type_code}")
    body, outgoing_type = _outgoing(file, text, fields or None)
    upstream = await _proxy(authed).raw("POST", BASE, content=body, content_type=outgoing_type)
    if upstream.status_code not in (200, 201):
        raise eds_error(upstream)
    try:
        raw = upstream.json()
        detail = to_detail(
            raw,
            _me(authed),
            can_register=_can_register(authed),
            by_section=bool(registrable_types(authed)),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise backend_unavailable("eds", "bad_import") from exc
    response.status_code = upstream.status_code
    return detail


@router.get("/types", response_model=ImportTypes, operation_id="listEdsImportTypes")
async def import_types(authed: Registrant) -> ImportTypes:
    """Типы и форматы окна «Импорт» этого сотрудника; `any` — возможность «Импорт»."""
    return ImportTypes(
        any=can_register_any(authed), types=offered_types(authed), formats=list(IMPORT_FORMATS)
    )


@router.get("", response_model=ImportPage, operation_id="listEdsImports")
async def list_imports(
    authed: Reader,
    view: Annotated[ImportView, Query()] = "all",
    q: Annotated[str | None, Query(max_length=200)] = None,
    type_code: Annotated[TypeCode | None, Query(alias="type")] = None,
    source: Annotated[ImportSource | None, Query()] = None,
    since: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    until: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ImportPage:
    params: dict[str, Any] = {"limit": limit}
    if view == "waiting":
        params["state"] = list(WAITING)
    elif view == "unread":
        params["state"] = "unreadable"
    elif view == "mine":
        params["author"] = _me(authed)
    elif view == "mine_waiting":
        params["state"] = list(WAITING)
        params["author"] = _me(authed)
    elif view == "partners":
        source = "cabinet"
    for key, value in (
        ("q", q),
        ("type", type_code),
        ("source", source),
        ("since", since),
        ("until", until),
        ("cursor", cursor),
    ):
        if value:
            params[key] = value
    raw = await _proxy(authed).request("GET", BASE, params=params)
    try:
        return to_page(raw, _me(authed))
    except (KeyError, TypeError) as exc:
        raise backend_unavailable("eds", "bad_import") from exc


@router.get("/counts", response_model=ImportCounts, operation_id="getEdsImportCounts")
async def import_counts(authed: Reader) -> ImportCounts:
    return await _proxy(authed).model(ImportCounts, "GET", f"{BASE}/counts")


#: Состояния, где «Открыть проверку» ведёт в окно ERP; у «Не прочитан» (ручной ввод) окно строит
#: сам ERP — там не спрашиваем.
REVIEW_STATES = ("awaiting_review", "done")


async def _can_review(
    authed: Authed, import_id: uuid.UUID
) -> tuple[bool | None, list[RefusalPerson] | None]:
    """Откроет ли ERP окно проверки этому сотруднику: правило ERP (`_gate`) спрашиваем, не
    копируем (N2). Нет ответа ERP — `None`, клиент судит по правам раздела. Отказ ERP называет
    тех, кто может разобрать (WAY-OUT-3)."""
    try:
        response = await authed.call("erp", "GET", f"/api/v1/ai/imports/{import_id}/access/")
    except (PlatformError, httpx.HTTPError):
        return None, None
    if response.status_code in (401, 403, 404):
        return False, None
    if response.status_code != 200:
        return None, None
    body = response.json()
    flag = body.get("can_review")
    if not isinstance(flag, bool):
        return None, None
    rows = body.get("who_can")
    found = who_can_of([r for r in rows if isinstance(r, dict)]) if isinstance(rows, list) else []
    return flag, [RefusalPerson.model_validate(p) for p in found or []] or None


async def _one(authed: Authed, import_id: uuid.UUID) -> ImportDetail:
    raw = await _proxy(authed).request("GET", f"{BASE}/{import_id}")
    try:
        detail = to_detail(
            raw,
            _me(authed),
            can_register=_can_register(authed),
            by_section=bool(registrable_types(authed)),
        )
    except (KeyError, TypeError) as exc:
        raise backend_unavailable("eds", "bad_import") from exc
    if detail.state in REVIEW_STATES:
        detail.can_review, detail.review_who_can = await _can_review(authed, import_id)
    detail.request_number = await _readable_request_number(authed, detail.source_ref)
    return detail


async def _readable_request_number(authed: Authed, source_ref: str | None) -> str | None:
    """Номер расчёта из ключа `legacy:request:<номер>` — только если он есть и читающему доступен
    (обычное чтение расчёта); иначе ссылки нет, ошибки нет."""
    from app.api.erp_calc import (
        ErpCalc,
    )  # поздно: erp_calc через eds_legacy_import сам зависит от этого модуля

    if not source_ref or not source_ref.startswith(REQUEST_REF_PREFIX):
        return None
    if not allows(authed.access, "erp.calc", "read"):
        return None
    number = source_ref[len(REQUEST_REF_PREFIX) :]
    try:
        await ErpCalc(authed.call).deal_id(number, any_request=True)
    except Exception:  # noqa: BLE001 — нет расчёта, нет доступа или ERP не ответила: карточка без ссылки
        return None
    return number


@router.get("/{id}", response_model=ImportDetail, operation_id="getEdsImport")
async def get_import(import_id: ImportId, authed: Reader) -> ImportDetail:
    return await _one(authed, import_id)


@router.post("/{id}/cancel", response_model=ImportDetail, operation_id="cancelEdsImport")
async def cancel_import(import_id: ImportId, authed: Registrant) -> ImportDetail:
    raw = await _proxy(authed).request("PATCH", f"{BASE}/{import_id}", json={"state": "cancelled"})
    try:
        return to_detail(
            raw,
            _me(authed),
            can_register=_can_register(authed),
            by_section=bool(registrable_types(authed)),
        )
    except (KeyError, TypeError) as exc:
        raise backend_unavailable("eds", "bad_import") from exc


@router.post("/{id}/reread", response_model=ImportDetail, operation_id="rereadEdsImport")
async def reread_import(import_id: ImportId, body: ImportReread, authed: Importer) -> ImportDetail:
    # Без выбора типа в EDS уходит пустое тело: «прочитать заново с прежней подсказкой».
    raw = await _proxy(authed).request(
        "POST", f"{BASE}/{import_id}/reread", json=body.model_dump(exclude_none=True)
    )
    try:
        return to_detail(
            raw,
            _me(authed),
            can_register=_can_register(authed),
            by_section=bool(registrable_types(authed)),
        )
    except (KeyError, TypeError) as exc:
        raise backend_unavailable("eds", "bad_import") from exc


@router.get(
    "/{id}/source",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
    operation_id="downloadEdsImportSource",
)
async def download_source(import_id: ImportId, authed: Reader) -> StreamingResponse:
    # Исходный файл отдаёт сам реестр по правилу видимости импорта (автор или читающий архив):
    # общий путь `/files/{id}` автору без прав EDS закрыт.
    response = await _proxy(authed).raw("GET", f"{BASE}/{import_id}/source", stream=True)
    if response.status_code != 200:
        try:
            await response.aread()
            raise eds_error(response)
        finally:
            await response.aclose()
    headers = {
        "Content-Disposition": response.headers.get("content-disposition") or "attachment",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
        "Cache-Control": "private, no-store",
    }
    return FileStream(response, headers, "application/octet-stream")
