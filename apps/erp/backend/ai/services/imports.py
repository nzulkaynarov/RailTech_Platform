"""Приём импорта из реестра EDS и фоновое чтение файла (ADR-0034 §4 п. 2, §8; ИМП-1б).

Поток: `eds.import.registered` → `apply_registered` заводит черновик (ровно один на `import_id`) и ставит фоновое задание
→ `run_parse` читает файл у EDS по служебному токену, прогоняет его через `recognition.recognize` под политикой защиты
данных и в **одной транзакции** сохраняет строки, обновляет черновик и публикует `erp.import.parsed`.

Повтор безопасен на каждом шаге: событие с тем же id отсекает inbox шины, событие с новым id и тем же `import_id` не даёт
второго черновика, второй запуск задания над уже прочитанным черновиком ничего не делает и второго события не публикует.
Номер импорта — только для показа и метаданных трейса; ключ везде — `import_id` (перенумерация его не меняет).
"""

from __future__ import annotations

import copy
import datetime as dt
import logging
import re
import uuid

from django.db import transaction
from django.utils import timezone
from integration.bus import get_bus
from integration.services import eds_files

from ..models import ImportDraft, ImportDraftRow
from .ai_policy import current_policy
from .context import trace_scope
from .recognition import (
    ORIGIN_PROPOSED,
    REASON_TYPE_UNKNOWN,
    STATE_REVIEW,
    STATE_UNREADABLE,
    TYPE_DICTIONARY,
    TYPE_PRICE_LIST,
    Recognition,
    hint_rejected,
    recognize,
)

logger = logging.getLogger(__name__)

#: Читается дольше — задание потеряно, перечитать можно (то же число, что у EDS и BFF).
STALE_PARSING = dt.timedelta(minutes=10)
#: `recognized_header` разбираемого черновика: тип выбрал человек (перечитывание), а не точка входа.
TYPE_CHOSEN = "type_chosen"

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


def apply_reread(data: dict) -> bool:
    """`eds.import.reread_requested` (без тупика): человек выбрал тип или просит прочитать заново. Прежний итог чтения
    (строки, снимок прочитанного, предложенный тип, причина, шапки) сбрасывается, выбранный тип становится подсказкой,
    черновик снова «Разбирается», ставится новое задание.

    EDS не видит отмену, выбор типа и применение в ERP (они меняют только черновик ERP), поэтому защищает только ERP:
    `applied` и `cancelled` не перечитываются никогда (отменённый не оживает, применённый не стирает итог), «Разбирается»
    с той же подсказкой моложе `STALE_PARSING` — чтение уже идёт (старше — задание потеряно: воркер убит, перезапуск, не
    поставилось, — и оно ставится заново). Подтверждённый в окне проверки тип (`type_code`) против другого выбранного,
    пока импорт «Ждёт проверки»: отказ — человек подтвердил тип осознанно, и его проверяемые строки молча не стираются.
    В «Не прочитан» (тип подтверждён, а строк не нашлось — тупик) новый выбор побеждает, как у `review.confirm_type`
    (последний выбор человека — и подсказка, и `type_code`). Перечитывание — новое чтение: `type_code` и обе шапки сбрасываются вместе со строками,
    чтобы файл не читался как один тип и не показывался как другой.

    `False` — читать нечего или нельзя: черновика нет (прежний вход, ещё не дошла регистрация), отказ выше, прочитанное
    с тем же типом. Отказ не исключение: приёмник шины подтверждает событие без повторов. Повтор безопасен: задание
    по уже прочитанному черновику ничего не делает, а устаревший итог прежней подсказки отбрасывается в `finish`."""
    import_id = uuid.UUID(str(data["import_id"]))
    chosen = data.get("type_code")
    with transaction.atomic():
        draft = ImportDraft.objects.select_for_update().filter(import_id=import_id).first()
        if draft is None:
            logger.info("import %s: reread requested without a draft, skipped", import_id)
            return False
        if draft.state in (ImportDraft.STATE_APPLIED, ImportDraft.STATE_CANCELLED):
            logger.warning("import %s: reread refused, the import is %s", import_id, draft.state)
            return False
        if (
            draft.state == ImportDraft.STATE_PARSING
            and chosen in (None, draft.type_hint)
            and timezone.now() - draft.updated_at < STALE_PARSING
        ):
            logger.info("import %s: reread skipped, the read is already running", import_id)
            return False
        if chosen and draft.type_code and draft.type_code != chosen and draft.state == ImportDraft.STATE_REVIEW:
            logger.warning(
                "import %s: reread refused, the type %s is already confirmed in the review", import_id, draft.type_code
            )
            return False
        same = chosen in (None, draft.type_hint, draft.proposed_type_code)
        if draft.state == ImportDraft.STATE_REVIEW and draft.rows_count and same:
            logger.info("import %s: reread with the same type skipped, already read", import_id)
            return False
        draft.rows.all().delete()
        # Выбор человека переживает неудачное чтение и «Прочитать заново» без типа: `type_code` пишет только человек
        # (окно проверки, ручной ввод), отметка в шапке — выбор из карточки.
        person_chose = bool(chosen or draft.type_code or draft.recognized_header.get(TYPE_CHOSEN))
        if chosen or draft.type_code:
            draft.type_hint = chosen or draft.type_code
        draft.state = ImportDraft.STATE_PARSING
        draft.proposed_type_code = draft.type_code = None
        # выбранный человеком тип чтение не перепроверяет
        draft.header, draft.recognized_rows = {}, []
        draft.recognized_header = {TYPE_CHOSEN: True} if person_chose else {}
        draft.rows_count = draft.proposals_count = 0
        draft.reason = ""
        draft.save()
        transaction.on_commit(lambda: enqueue_parse(import_id))
    return True


def no_dead_end(result: Recognition) -> Recognition:
    """Импорт без строк не остаётся «Ждёт проверки»: проверять нечего, а у человека нет действия. Он «Не прочитан» с
    причиной — тип не определён (`type_unknown`: выбрать тип одним нажатием), строк не найдено (`no_rows`) или причина
    чтения кодом (`ai_unavailable`…), и «Прочитать заново» открыто. Исключение — подсказка точки входа не
    подтвердилась чтением (`type_unknown` назван самим чтением): окно проверки открывается на выборе типа."""
    if result.state != STATE_REVIEW or result.rows or result.reason == REASON_TYPE_UNKNOWN:
        return result
    reason = result.reason or ("no_rows" if result.type_code else "type_unknown")
    return Recognition(STATE_UNREADABLE, result.type_code, [], reason)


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
    hint = draft.type_hint
    chosen = bool(draft.recognized_header.get(TYPE_CHOSEN)) or (hint is not None and draft.type_code == hint)
    policy = current_policy()
    label = "cabinet-user" if draft.author_kind == "cabinet" else "crm-user"
    try:
        # Паспорт вызова (ADR-0035): сессия и запись — `import_id`, автор — идентификатор без имени; содержимое файла в
        # Langfuse не копирует шлюз (строгая маска журнала).
        with trace_scope(
            str(import_id),
            job_feature=TRACE_FEATURE,
            pii_policy=policy,
            user_label=f"{label}-{draft.author_ref}",
            author_kind="cabinet_user" if draft.author_kind == "cabinet" else "employee",
            record_kind="import",
            record_id=str(import_id),
        ):
            result = cached_result(import_id, draft.file_sha256, hint, chosen=chosen) or no_dead_end(
                recognize(content, draft.file_name, type_hint=hint, policy=policy, chosen=chosen)
            )
    except Exception:  # noqa: BLE001 — любой сбой чтения не должен оставлять импорт «Разбирается» навсегда
        logger.exception("import %s: read failed", import_id)
        result = Recognition(STATE_UNREADABLE, reason="read_failed")
    finished = finish(import_id, result, hint=hint)
    if finished and result.state == STATE_REVIEW and result.type_code not in (None, TYPE_DICTIONARY):
        fill_matches_safely(import_id)
    return finished


def fill_matches_safely(import_id: uuid.UUID) -> None:
    """Подбор «Похоже» и «уже есть» для строк прайса — сразу после разбора, в фоне; сбой подбора окно не ломает: подбор
    досчитает проверка или повторный запуск (`ai.import_matches`)."""
    from . import import_jobs

    try:
        import_jobs.ensure_matches(import_id)  # та же фоновая задача и тот же ключ, что у чтения окна и проверки
    except Exception:  # noqa: BLE001 — окно открывается и без подбора
        logger.exception("import %s: matching failed", import_id)


def cached_result(
    import_id: uuid.UUID, sha256: str, type_code: str | None, *, chosen: bool = False
) -> Recognition | None:
    """Тот же файл уже прочитан другим импортом с тем же типом: берём **снимок прочитанного** (`recognized_rows` — итог
    чтения до окна проверки), платный вызов модели не повторяется. Строки донора (`ImportDraftRow`) не копируются: в них
    правки, принятия, добавленные и удалённые человеком строки — это решения проверяющего своего импорта, и в другой
    импорт они не переходят (ADR-0034 §3: в базу идёт только принятое человеком этого импорта)."""
    if not type_code:
        return None
    donor = (
        ImportDraft.objects.filter(file_sha256=sha256, proposed_type_code=type_code)
        .exclude(import_id=import_id)
        .exclude(recognized_rows=[])
        .order_by("id")
        .first()
    )
    if donor is None:
        return None
    rows = donor.recognized_rows
    if type_code == TYPE_PRICE_LIST and hint_rejected(
        [row.get("values", {}) for row in rows],
        by_model=any(row.get("origin") == ORIGIN_PROPOSED for row in rows),
        chosen=chosen,
    ):
        # тот же файл у другого импорта цен не показал: платный вызов не повторяется, тип называет человек
        return Recognition(STATE_REVIEW, reason=REASON_TYPE_UNKNOWN)
    return Recognition(
        STATE_REVIEW, type_code, copy.deepcopy(donor.recognized_rows), header=copy.deepcopy(donor.recognized_header)
    )


def mark_unreadable(import_id: uuid.UUID, reason: str) -> bool:
    return finish(import_id, Recognition(STATE_UNREADABLE, reason=reason))


_ANY_HINT = object()


def finish(import_id: uuid.UUID, result: Recognition, *, hint: object = _ANY_HINT) -> bool:
    """Строки, черновик и `erp.import.parsed` — одной транзакцией; уже прочитанный черновик не трогается. Итог чтения
    с прежней подсказкой типа (`hint`), пока человек уже выбрал другой тип, отбрасывается: новое чтение в очереди."""
    with transaction.atomic():
        draft = ImportDraft.objects.select_for_update().filter(import_id=import_id).first()
        if draft is None or draft.state != ImportDraft.STATE_PARSING:
            return False
        if hint is not _ANY_HINT and draft.type_hint != hint:
            return False
        ImportDraftRow.objects.bulk_create(
            ImportDraftRow(draft=draft, position=position, data=row)
            for position, row in enumerate(result.rows, start=1)
        )
        # прочитать не удалось — выбор человека остаётся на черновике для следующего чтения
        keep_choice = not result.rows and bool(
            draft.recognized_header.get(TYPE_CHOSEN) or (draft.type_code and draft.type_code == draft.type_hint)
        )
        draft.state = result.state
        draft.proposed_type_code = result.type_code
        draft.rows_count = len(result.rows)
        draft.proposals_count = result.proposals_count
        draft.reason = result.reason or ""
        draft.recognized_header = {**(result.header or {}), **({TYPE_CHOSEN: True} if keep_choice else {})}
        draft.recognized_rows = copy.deepcopy(result.rows)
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
