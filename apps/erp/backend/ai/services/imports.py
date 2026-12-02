"""Приём импорта из реестра EDS и фоновое чтение файла (ADR-0034 §4 п. 2, §8; ИМП-1б).

Поток: `eds.import.registered` → `apply_registered` заводит черновик (ровно один на `import_id`) и ставит фоновое задание
→ `run_parse` читает файл у EDS по служебному токену, прогоняет его через `recognition.recognize` под политикой защиты
данных и в **одной транзакции** сохраняет строки, обновляет черновик и публикует `erp.import.parsed`.

Повтор безопасен на каждом шаге: событие с тем же id отсекает inbox шины, событие с новым id и тем же `import_id` не даёт
второго черновика, второй запуск задания над уже прочитанным черновиком ничего не делает и второго события не публикует.
Номер импорта — только для показа и метаданных трейса; ключ везде — `import_id` (перенумерация его не меняет).
"""

from __future__ import annotations

import logging
import re
import uuid

from django.db import transaction
from integration.bus import get_bus
from integration.services import eds_files

from ..models import ImportDraft, ImportDraftRow
from .ai_policy import current_policy
from .context import trace_scope
from .recognition import STATE_UNREADABLE, Recognition, recognize

logger = logging.getLogger(__name__)

PARSED_EVENT = "uz.railtech.erp.import.parsed.v1"
#: Ключ источника у прежних входов Платформы («Загрузить прайс» — `legacy:price`, «Разобрать заявку» — `legacy:request`):
#: файл уже разбирает прежний путь (ИМП-1г-2), второй черновик и второе чтение не нужны.
LEGACY_REF_PREFIX = "legacy:"
TRACE_FEATURE = "import"


def is_legacy(data: dict) -> bool:
    ref = (data.get("source") or {}).get("ref")
    return isinstance(ref, str) and ref.startswith(LEGACY_REF_PREFIX)


def apply_legacy(import_id: uuid.UUID) -> None:
    """Импорт прежнего входа: файл читает прежний экран, поэтому черновика и чтения при регистрации нет, и итога она
    не публикует: состояние даёт `report_legacy_read` — когда ERP прочитала файл («Ждёт проверки») или не смогла
    («Не прочитан» с причиной). До этого импорт честно «Разбирается»."""
    logger.info("import %s: legacy entry, no draft", import_id)


_REASON = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def legacy_read_failure(result) -> str | None:
    """Код причины, если итог прежнего входа — отказ (`{"error": КОД}` или `{"status": "error", "message": КОД}`);
    `None` — файл прочитан."""
    if not isinstance(result, dict):
        return None
    code = result.get("error")
    if code is None and result.get("status") == "error":
        code = result.get("message")
    if code is None:
        return None
    code = str(code)
    return code.lower() if _REASON.match(code) else "read_failed"


def report_legacy_read(import_id, author_ref: int | None, reason: str | None) -> None:
    """Итог чтения файла прежним входом (проверка прайса, «Разобрать заявку») → `erp.import.parsed`: «Ждёт проверки»
    или «Не прочитан» с причиной. `author_ref` — автор запроса: EDS не примет итог от чужого."""
    with transaction.atomic():
        get_bus().publish(
            PARSED_EVENT,
            {
                "import_id": str(import_id),
                "part_id": None,
                "author_ref": author_ref,
                "state": STATE_UNREADABLE if reason else ImportDraft.STATE_REVIEW,
                "proposed_type_code": None,
                "rows_count": 0,
                "proposals_count": 0,
                "reason": reason,
            },
            subject=str(import_id),
        )


def apply_registered(data: dict) -> tuple[ImportDraft | None, bool]:
    """`eds.import.registered`: черновик по `import_id` и задание чтения. Повтор возвращает прежний черновик (`False`).
    Импорт прежнего входа (`source.ref` = `legacy:…`) черновика не получает: `(None, False)`."""
    import_id = uuid.UUID(str(data["import_id"]))
    if is_legacy(data):
        apply_legacy(import_id)
        return None, False
    file, source, author = data["file"], data["source"], data["author"]
    with transaction.atomic():
        draft, created = ImportDraft.objects.get_or_create(
            import_id=import_id,
            defaults={
                "number": data["number"],
                "type_hint": data.get("type_hint"),
                "file_name": file["name"],
                "file_sha256": file["sha256"],
                "source_kind": source["kind"],
                "author_kind": author["kind"],
                "author_ref": author["ref"],
            },
        )
        if created:
            transaction.on_commit(lambda: enqueue_parse(import_id))
    return draft, created


def enqueue_parse(import_id: uuid.UUID) -> None:
    from ai.tasks import parse_import

    parse_import.delay(str(import_id))


def run_parse(import_id: uuid.UUID) -> bool:
    """Прочитать файл импорта и сохранить итог. `False` — читать нечего (нет черновика или он уже прочитан).
    `EdsFileUnavailable` (сеть, 5xx) идёт наружу: задание повторит."""
    draft = ImportDraft.objects.filter(import_id=import_id).first()
    if draft is None or draft.state != ImportDraft.STATE_PARSING:
        return False
    fetched = eds_files.fetch_import_file(str(import_id))
    if fetched is None:
        return finish(import_id, Recognition(STATE_UNREADABLE, reason="file_unavailable"))
    _name, content = fetched
    policy = current_policy()
    label = "cabinet-user" if draft.author_kind == "cabinet" else "crm-user"
    try:
        # Трассировка (ADR-0034 §8): сессия — `import_id`, номер только в метаданных, автор — идентификатор без имени,
        # содержимое файла в Langfuse не копируется (`mask_input` у вызовов с файлом).
        with trace_scope(
            str(import_id),
            job_feature=TRACE_FEATURE,
            pii_policy=policy,
            user_label=f"{label}-{draft.author_ref}",
            extra_metadata={"import_number": draft.number},
        ):
            result = recognize(content, draft.file_name, type_hint=draft.type_hint, policy=policy)
    except Exception:  # noqa: BLE001 — любой сбой чтения не должен оставлять импорт «Разбирается» навсегда
        logger.exception("import %s: read failed", import_id)
        result = Recognition(STATE_UNREADABLE, reason="read_failed")
    return finish(import_id, result)


def mark_unreadable(import_id: uuid.UUID, reason: str) -> bool:
    return finish(import_id, Recognition(STATE_UNREADABLE, reason=reason))


def finish(import_id: uuid.UUID, result: Recognition) -> bool:
    """Строки, черновик и `erp.import.parsed` — одной транзакцией; уже прочитанный черновик не трогается."""
    with transaction.atomic():
        draft = ImportDraft.objects.select_for_update().filter(import_id=import_id).first()
        if draft is None or draft.state != ImportDraft.STATE_PARSING:
            return False
        ImportDraftRow.objects.bulk_create(
            ImportDraftRow(draft=draft, position=position, data=row)
            for position, row in enumerate(result.rows, start=1)
        )
        draft.state = result.state
        draft.proposed_type_code = result.type_code
        draft.rows_count = len(result.rows)
        draft.proposals_count = result.proposals_count
        draft.reason = result.reason or ""
        draft.recognized_header = result.header or {}
        draft.save()
        get_bus().publish(
            PARSED_EVENT,
            {
                "import_id": str(import_id),
                "part_id": None,
                "state": result.state,
                "proposed_type_code": result.type_code,
                "rows_count": draft.rows_count,
                "proposals_count": draft.proposals_count,
                "reason": result.reason,
            },
            subject=str(import_id),
        )
    return True
