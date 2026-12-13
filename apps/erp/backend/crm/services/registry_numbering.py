"""Настройка нумерации реестра EDS — единственный источник в ERP (SET-01, DM-NUMBERING-1, срез «расширить»).

Обозначения (`letter_in`, `outgoing`, …) и шаблон номера вида `import` хранятся в `DocumentNumberingScheme.registry_settings`
платформенной строки (company=NULL): один человек правит их в одном редакторе («Настройки · Нумерация»). EDS держит копию в
`number_labels` и выдаёт номера по ней — при недоступной ERP тоже; копию обновляет событие `erp.numbering.updated`
(в той же транзакции, что и сохранение). Счётчиков здесь нет: их держит каждый домен (SET-13, SET-14); выданные номера не
меняются.

Запись: в срезе 1 пишущая сторона фактически EDS — человек правит настройку там (проверка `bus.manage`), EDS публикует
`eds.numbering.snapshot` в режиме `apply` с временем записи; ERP хранит и раздаёт (`apply_snapshot`), снимок старше
`registry_updated_at` не откатывает. Права ERP на запись нет ни у кого — это вопрос среза «сузить».

Перенос: до этого среза настройку держал только EDS. Его снимок `eds.numbering.snapshot` ERP принимает так, что значение
вида кладётся, ТОЛЬКО если своего у ERP нет, — первая публикация ERP не затирает настроенные в EDS обозначения.
Номер по обозначению не разбирается: обозначение — латиница и цифры, до 16 знаков (СЦ-5).
"""

import re
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

from django.core.exceptions import ValidationError
from django.db import transaction

NUMBERING_UPDATED = "uz.railtech.erp.numbering.updated.v1"
# Виды номеров реестра EDS (`app/services/numbering.py` EDS) и виды, шаблон которых правится.
REGISTRY_KINDS = ("letter_in", "outgoing", "memo", "application", "report", "import")
TEMPLATE_KINDS = ("import",)
# Умолчания EDS (`DEFAULT_LABELS` в `apps/eds/app/services/numbering.py`): нужны, чтобы повторить правило EDS «обозначение не
# совпадает с обозначением другого вида» и для видов, у которых значение не задано.
EDS_DEFAULT_LABELS = {
    "letter_in": "IN",
    "outgoing": "OUT",
    "memo": "MEMO",
    "application": "APP",
    "report": "REP",
    "import": "IMP",
}
_LABEL = re.compile(r"[A-Z0-9]{1,16}")
# Шаблон: части {label}, {year}|{yy}, {seq:N} и разделители - / . ; ширину столбца вида проверяет EDS при применении.
_PART = re.compile(r"\{(label|year|yy|seq:[1-9])\}")
_SEPARATORS = re.compile(r"[-/.]*")
MAX_TEMPLATE = 64


def _invalid(field: str, reason: str) -> ValidationError:
    return ValidationError({field: reason})


def _check_label(kind: str, value: Any) -> str:
    label = value.strip() if isinstance(value, str) else ""
    if not _LABEL.fullmatch(label):
        raise _invalid(f"registry_labels.{kind}", "invalid_label")
    return label


def _check_template(kind: str, value: Any) -> str:
    template = value.strip() if isinstance(value, str) else ""
    parts = _PART.findall(template)
    valid = (
        0 < len(template) <= MAX_TEMPLATE
        and "label" in parts
        and sum(1 for p in parts if p.startswith("seq")) == 1
        and any(p in ("year", "yy") for p in parts)
        and _SEPARATORS.fullmatch(_PART.sub("", template)) is not None
    )
    if not valid:
        raise _invalid(f"registry_templates.{kind}", "invalid_template")
    return template


def _row(*, lock: bool = False):
    from documents.models import DocumentNumberingScheme

    rows = DocumentNumberingScheme.objects.select_for_update() if lock else DocumentNumberingScheme.objects
    # Платформенная строка с умолчаниями действует так же, как её отсутствие (`numbering._resolve_scheme`). Она одна:
    # частичный уникальный индекс `docnumscheme_one_platform_row`; параллельное создание повторяет чтение.
    row, _ = rows.get_or_create(company=None)
    return row


def _label_taken(kind: str, current: Mapping[str, Mapping[str, str]], label: str) -> bool:
    """Обозначение уже у другого вида реестра (как в EDS: без учёта регистра, умолчания тоже считаются)."""
    return any(
        other != kind and label.casefold() == current.get(other, {}).get("label", default).casefold()
        for other, default in EDS_DEFAULT_LABELS.items()
    )


def registry_settings() -> Dict[str, Dict[str, str]]:
    """Заданные человеком значения по видам реестра: `{вид: {label?, template?}}`; неизвестное в хранилище отбрасывается."""
    from documents.models import DocumentNumberingScheme

    row = DocumentNumberingScheme.objects.filter(company__isnull=True).only("registry_settings").first()
    stored = (row.registry_settings if row else None) or {}
    return {k: dict(v) for k, v in stored.items() if k in REGISTRY_KINDS and isinstance(v, dict) and v}


@transaction.atomic
def _publish(settings: Mapping[str, Mapping[str, str]], written_at: Optional[datetime] = None) -> None:
    """`written_at` — время записи в EDS, которой установлена настройка: по нему EDS отличает запоздавшее подтверждение прежней
    записи от новой (время публикации здесь «сейчас» и для этого не годится)."""
    from integration.bus import get_bus

    data: Dict[str, Any] = {"registry": {k: dict(v) for k, v in settings.items()}}
    if written_at is not None:
        data["written_at"] = written_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    get_bus().publish(NUMBERING_UPDATED, data, subject="numbering")


def set_registry_settings(
    labels: Optional[Mapping[str, str]] = None,
    templates: Optional[Mapping[str, str]] = None,
    *,
    written_at: Optional[datetime] = None,
) -> bool:
    """Запись обозначений и шаблонов видов. Неизвестный вид, не латиница или негодный шаблон — `ValidationError`
    (ничего не сохраняется). `written_at` — время записи в EDS: запись старше уже принятой не применяется (`False`).
    Публикует снимок в той же транзакции, если что-то изменилось; `True` — изменилось."""
    labels, templates = labels or {}, templates or {}
    wanted: Dict[str, Dict[str, str]] = {}
    for kind, value in labels.items():
        if kind not in REGISTRY_KINDS:
            raise _invalid(f"registry_labels.{kind}", "unknown_kind")
        wanted.setdefault(kind, {})["label"] = _check_label(kind, value)
    for kind, value in templates.items():
        if kind not in TEMPLATE_KINDS:
            raise _invalid(f"registry_templates.{kind}", "kind_not_supported")
        wanted.setdefault(kind, {})["template"] = _check_template(kind, value)
    if not wanted:
        return False
    with transaction.atomic():
        row = _row(lock=True)
        if written_at is not None and row.registry_updated_at is not None and written_at < row.registry_updated_at:
            return False
        current = {k: dict(v) for k, v in (row.registry_settings or {}).items()}
        changed = False
        for kind, parts in wanted.items():
            merged = {**current.get(kind, {}), **parts}
            if merged != current.get(kind):
                current[kind], changed = merged, True
        for kind, parts in wanted.items():
            if "label" in parts and _label_taken(kind, current, parts["label"]):
                raise _invalid(f"registry_labels.{kind}", "label_taken")
        stamp = written_at is not None and written_at != row.registry_updated_at
        if changed or stamp:
            row.registry_settings = current
            if written_at is not None:
                row.registry_updated_at = written_at
            row.save(update_fields=["registry_settings", "registry_updated_at", "updated_at"])
        if changed:
            _publish(registry_settings(), row.registry_updated_at)
    return changed


def apply_snapshot(registry: Mapping[str, Mapping[str, Any]], written_at: datetime) -> bool:
    """Снимок EDS в режиме `apply`: человек правил настройку в EDS — значения кладутся как есть, но не старше уже принятой
    записи. Негодное значение или вид, обозначение которого занято, пропускается, остальное принимается. `True` — изменилось.
    """
    labels: Dict[str, str] = {}
    templates: Dict[str, str] = {}
    for kind, parts in (registry or {}).items():
        if kind not in REGISTRY_KINDS or not isinstance(parts, Mapping):
            continue
        for part, check, target in (("label", _check_label, labels), ("template", _check_template, templates)):
            if part not in parts or (part == "template" and kind not in TEMPLATE_KINDS):
                continue
            try:
                target[kind] = check(kind, parts[part])
            except ValidationError:
                continue
    try:
        return set_registry_settings(labels, templates, written_at=written_at)
    except ValidationError:
        pass
    # Что-то из присланного занято другим видом: берём по одному значению, занятое пропускаем.
    changed = False
    for kind, value in labels.items():
        try:
            changed = set_registry_settings({kind: value}, written_at=written_at) or changed
        except ValidationError:
            continue
    for kind, value in templates.items():
        changed = set_registry_settings(None, {kind: value}, written_at=written_at) or changed
    return changed


def accept_transfer(registry: Mapping[str, Mapping[str, Any]]) -> bool:
    """Снимок EDS (`eds.numbering.snapshot`): значение вида кладётся, только если у ERP значения этого вида ещё нет; то, что
    у ERP уже есть, не заменяется. Негодное значение и неизвестный вид пропускаются. Если что-то принято, публикует
    `erp.numbering.updated` (EDS получает значение от единственного источника). `True` — принято."""
    accepted: Dict[str, Dict[str, str]] = {}
    with transaction.atomic():
        row = _row(lock=True)
        current = {k: dict(v) for k, v in (row.registry_settings or {}).items()}
        for kind, parts in (registry or {}).items():
            if kind not in REGISTRY_KINDS or not isinstance(parts, Mapping):
                continue
            have = current.get(kind, {})
            for part, check in (("label", _check_label), ("template", _check_template)):
                if part in have or part not in parts or (part == "template" and kind not in TEMPLATE_KINDS):
                    continue
                try:
                    value = check(kind, parts[part])
                except ValidationError:
                    continue
                if part == "label" and _label_taken(kind, current, value):
                    continue
                current.setdefault(kind, {})[part] = value
                accepted.setdefault(kind, {})[part] = value
        if accepted:
            row.registry_settings = current
            row.save(update_fields=["registry_settings", "updated_at"])
            _publish(registry_settings(), row.registry_updated_at)
    return bool(accepted)
