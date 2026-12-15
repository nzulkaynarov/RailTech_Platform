"""`erp.import.applied` (ADR-0034 §4 п. 3, §6; ИМП-1б-2): что создано и обновлено применением импорта реестра.

Накопитель собирает записи по ходу применения, `publish` кладёт событие в outbox. Вызывать внутри той же транзакции,
что и запись карточек, цен и строк: откатилась запись — события нет. Ключ повтора у приёмника EDS — `import_id` и запись;
повторное применение того же файла вторых ссылок не даёт. Список `records` усечён (в схеме — до 200 записей вида), полные
числа — в `totals`: прайс на тысячи строк не раздувает событие.
"""

from __future__ import annotations

from collections import defaultdict

from django.db import transaction
from django.utils import timezone
from integration.bus import get_bus

APPLIED_EVENT = "uz.railtech.erp.import.applied.v1"
CANCELLED_EVENT = "uz.railtech.erp.import.cancelled.v1"
PRICE_LIST_TYPE = "price_list"
REQUEST_TYPE = "request"
DICTIONARY_TYPE = "dictionary"
#: Не больше стольких записей каждого вида в списке события; остальное — только в `totals`.
MAX_RECORDS_PER_KIND = 200
KINDS = ("catalog_item", "supplier_price", "request_line")
MAX_LABEL = 200


def crm_user_id_of(user) -> int | None:
    """CRM-идентификатор сотрудника ERP (`CrmUserMapping`); `None` — сопоставления нет (EDS такой итог не примет)."""
    from integration.models import CrmUserMapping

    pk = getattr(user, "pk", user)
    if pk is None:
        return None
    return CrmUserMapping.objects.filter(user_id=pk).values_list("crm_user_id", flat=True).first()


class AppliedRecords:
    """Созданное и обновлённое одним применением импорта: записи вида (усечённо) и числа по видам."""

    def __init__(self) -> None:
        self._records: dict[str, list[dict]] = defaultdict(list)
        self._totals: dict[str, dict[str, int]] = {}
        self._seen: set[tuple[str, str]] = set()

    def add(self, kind: str, record_id, label: str, action: str, *, parent_ref=None) -> None:
        """Запись вида `kind`; одна и та же запись, встреченная дважды (две строки файла на одну карточку), считается раз."""
        key = (kind, str(record_id))
        if key in self._seen:
            return
        self._seen.add(key)
        counts = self._totals.setdefault(kind, {"created": 0, "updated": 0})
        counts[action] += 1
        if len(self._records[kind]) < MAX_RECORDS_PER_KIND:
            self._records[kind].append(
                {
                    "kind": kind,
                    "id": str(record_id),
                    "label": (label or "").strip()[:MAX_LABEL],
                    "parent_ref": None if parent_ref is None else str(parent_ref),
                    "action": action,
                }
            )

    def __bool__(self) -> bool:
        return bool(self._totals)

    @transaction.atomic
    def publish(self, import_id, type_code: str | None, *, author_ref: int | None, part_id=None) -> bool:
        """Событие в outbox, если по импорту что-то записано; `False` — писать было нечего, события нет.

        `author_ref` — CRM-идентификатор того, кто применяет (`crm_user_id_of`): EDS принимает итог только от автора
        импорта, чужой `import_id` в запросе к ERP ссылок и «Завершён» чужому импорту не даёт."""
        if not self:
            return False
        get_bus().publish(
            APPLIED_EVENT,
            {
                "import_id": str(import_id),
                "part_id": None if part_id is None else str(part_id),
                "author_ref": author_ref,
                "type_code": type_code,
                "records": [row for kind in KINDS for row in self._records.get(kind, [])],
                "totals": [{"kind": kind, **self._totals[kind]} for kind in KINDS if kind in self._totals],
            },
            subject=str(import_id),
        )
        return True


@transaction.atomic
def publish_cancelled(
    import_id, *, author_ref: int | None, cancelled_by: int | None, removed: list[tuple[str, str]], part_id=None
) -> None:
    """`erp.import.cancelled` в outbox: отмена импорта дошла до реестра EDS («Отменён», ссылки «Создано» на удалённое
    сняты, в журнале — кто и когда). Вызывать в той же транзакции, что и удаление созданного: откатилось удаление —
    события нет. `removed` — удалённые записи `(вид, идентификатор)`; обновлённые импортом чужие записи сюда не входят.
    """
    get_bus().publish(
        CANCELLED_EVENT,
        {
            "import_id": str(import_id),
            "part_id": None if part_id is None else str(part_id),
            "author_ref": author_ref,
            "cancelled_by": cancelled_by,
            "cancelled_at": timezone.now().isoformat(),
            "removed_records": [{"kind": kind, "id": record_id} for kind, record_id in removed],
        },
        subject=str(import_id),
    )
