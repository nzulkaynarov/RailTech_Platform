"""Прежние входы «Загрузить прайс» и «Разобрать заявку» регистрируют импорт в EDS (ИМП-1г-2).

Файл (или текст) уходит в реестр импортов как источник `platform` с ключом `legacy:price` или
`legacy:request`: номер и исходный файл видны в архиве, а ERP по этому ключу НЕ заводит второй
черновик и не читает файл второй раз (разбор идёт прежним путём, экран проверки не меняется до
ИМП-2). Регистрация — приложение к прежнему входу: она не блокирует его и не меняет его ответ при
отказе (нет права, EDS недоступен) — тогда номера просто нет.

Порядок «регистрация → ERP с `import_id` → итог чтения»: импорт регистрируется ДО запроса
к ERP, ERP получает его номер и по итогу чтения публикует `erp.import.parsed` («Ждёт
проверки» или «Не прочитан» с причиной). Отказ ERP до постановки задания
(`discard_legacy`) закрывает только что созданный импорт, чтобы он не висел «Разбирается».
"""

import re
import uuid
from typing import Literal

import structlog

from app.api.eds_imports import BASE, REQUEST_REF_PREFIX, _outgoing, _parse_form
from app.deps import Authed
from app.eds_documents import EdsProxy
from app.errors import PlatformError
from app.import_types import PRICE_LIST, REQUEST, may_register
from app.schemas_eds_imports import LegacyImportRef

log = structlog.get_logger()

LegacyEntry = Literal["price", "request"]
MAX_LEGACY_BYTES = 25 * 1024 * 1024
_REF_PREFIX = "legacy:"
# IMP-OWN: номер своего импорта получает тот, кто ведёт прежний вход, «Импорт» не нужен — право
# берётся из общей карты
# `import_types.TYPE_CAPABILITY`; EDS принимает от любого сотрудника только ключи `legacy:price` и
# `legacy:request`.
_ENTRY_TYPE: dict[LegacyEntry, str] = {"price": PRICE_LIST, "request": REQUEST}


#: Номер расчёта в ключе источника: ровно то, что принимает EDS
#: (`legacy:request:<номер>`, латиница, цифры, `-/_.`).
_REQUEST_NUMBER = re.compile(r"(?!.*\.\.)[A-Za-z0-9_/-][A-Za-z0-9._/-]{0,39}")


def source_ref_for(entry: LegacyEntry, request_number: str | None) -> str:
    """Ключ источника: у «Разобрать заявку» с известным номером расчёта — `legacy:request:<номер>`
    (номер ставит BFF из уже проверенного номера расчёта, не из тела запроса); номер
    неподходящего вида — прежний ключ без номера."""
    if entry == "request" and request_number and _REQUEST_NUMBER.fullmatch(request_number):
        return f"{REQUEST_REF_PREFIX}{request_number}"
    return f"{_REF_PREFIX}{entry}"


def _may_register(authed: Authed, entry: LegacyEntry) -> bool:
    return may_register(authed, _ENTRY_TYPE[entry])


async def register_legacy(
    authed: Authed,
    entry: LegacyEntry,
    *,
    body: bytes | None = None,
    content_type: str = "",
    text: str | None = None,
    request_number: str | None = None,
    file: tuple[str, bytes, str] | None = None,
) -> LegacyImportRef | None:
    """Зарегистрировать импорт: `body` — multipart как пришёл от браузера, либо `text`, либо готовый
    `file` (имя, байты, тип) — например, файл заявки, который BFF сам взял у ERP."""
    if not _may_register(authed, entry):
        return None
    try:
        if file is not None and len(file[1]) > MAX_LEGACY_BYTES:
            return None
        if body is not None:
            if len(body) > MAX_LEGACY_BYTES:
                return None
            file, text = _parse_form(body, content_type)
            if file is None:
                return None
        if file is None and not (text and text.strip()):
            return None
        payload, outgoing_type = _outgoing(
            file,
            None if file is not None else text,
            {"source_kind": "platform", "source_ref": source_ref_for(entry, request_number)},
        )
        response = await EdsProxy(authed.call).raw(
            "POST", BASE, content=payload, content_type=outgoing_type, preparatory=True
        )
        if response.status_code not in (200, 201):
            log.warning("legacy_import_refused", entry=entry, status=response.status_code)
            return None
        raw = response.json()
        return LegacyImportRef(import_id=raw["import_id"], number=raw["number"])
    except (PlatformError, ValueError, KeyError, TypeError) as exc:
        log.warning("legacy_import_failed", entry=entry, error=type(exc).__name__)
        return None
    except Exception as exc:  # noqa: BLE001 — регистрация не должна ронять прежний вход (сеть, таймаут EDS)
        log.warning("legacy_import_unavailable", entry=entry, error=type(exc).__name__)
        return None


async def own_legacy_import(
    authed: Authed, import_id: uuid.UUID | None, entry: LegacyEntry = "price"
) -> str | None:
    """Номер импорта для ERP при «Применить» / «Добавить выбранные» прежнего входа (ИМП-1б-2).

    Только свой импорт с ключом `legacy:…`. Чужой, не прежнего входа или недоступный
    (нет права, EDS не ответил) — `None`: ERP применяет как раньше, без начала `import`
    и итога в архиве; применение из-за реестра не ломается.
    """
    if import_id is None or not _may_register(authed, entry):
        return None
    try:
        response = await EdsProxy(authed.call).raw("GET", f"{BASE}/{import_id}")
        if response.status_code != 200:
            return None
        raw = response.json()
        author = raw["author"]
        mine = author["kind"] == "employee" and int(author["ref"]) == int(authed.data.user_id)
        legacy = str(raw.get("source_ref") or "").startswith(_REF_PREFIX)
        return str(import_id) if mine and legacy else None
    except Exception as exc:  # noqa: BLE001 — реестр не должен ронять применение (сеть, таймаут EDS, чужой формат)
        log.warning("legacy_import_check_failed", error=type(exc).__name__)
        return None


async def live_legacy_import(authed: Authed, import_id: str | None) -> LegacyImportRef | None:
    """Живой (не закрытый, не «Не прочитан») свой импорт прежнего входа по номеру из ERP.

    Второе окно разбора того же файла получает импорт идущего задания, а не заводит ещё один.
    Нет, чужой, закрыт или EDS не ответил — `None`."""
    if not import_id:
        return None
    try:
        response = await EdsProxy(authed.call).raw("GET", f"{BASE}/{import_id}")
        if response.status_code != 200:
            return None
        raw = response.json()
        author = raw["author"]
        mine = author["kind"] == "employee" and int(author["ref"]) == int(authed.data.user_id)
        live = raw.get("state") not in ("done", "cancelled", "unreadable")
        legacy = str(raw.get("source_ref") or "").startswith(_REF_PREFIX)
        if not (mine and live and legacy):
            return None
        return LegacyImportRef(import_id=raw["import_id"], number=raw["number"])
    except Exception as exc:  # noqa: BLE001 — реестр не должен ронять разбор
        log.warning("legacy_import_live_check_failed", error=type(exc).__name__)
        return None


async def discard_legacy(authed: Authed, registered: LegacyImportRef | None) -> None:
    """ERP отклонила запрос после регистрации: отменить только что созданный импорт."""
    if registered is None:
        return
    try:
        await EdsProxy(authed.call).raw(
            "PATCH", f"{BASE}/{registered.import_id}", json={"state": "cancelled"}, preparatory=True
        )
    except Exception as exc:  # noqa: BLE001 — уборка вторична: исходная ошибка ERP важнее
        log.warning("legacy_import_discard_failed", error=type(exc).__name__)
