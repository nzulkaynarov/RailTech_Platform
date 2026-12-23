"""Настройка нумерации реестра EDS — единственный источник в ERP (SET-01, DM-NUMBERING-1, срез «расширить»).

Обозначения (`letter_in`, `outgoing`, …) и шаблон номера вида `import` хранятся в `DocumentNumberingScheme.registry_settings`
платформенной строки (company=NULL): один человек правит их в одном редакторе («Настройки · Нумерация»). EDS держит копию в
`number_labels` и выдаёт номера по ней — при недоступной ERP тоже; копию обновляет событие `erp.numbering.updated`
(в той же транзакции, что и сохранение). Счётчиков здесь нет: их держит каждый домен (SET-13, SET-14); выданные номера не
меняются.

Запись — только здесь (срез «сузить»): «Настройки · Нумерация» (`PATCH crm/numbering-scheme/`, `save_registry_settings`),
право — `team.manage` (код раздела `admin`, прежнее `bus.manage` EDS); EDS только принимает событие.

Перенос: всё, что настроено в EDS до переезда записи, EDS присылает снимком `eds.numbering.snapshot` при старте воркера.
`if_absent` кладёт значение вида, ТОЛЬКО если своего у ERP нет; `apply` со временем последней записи в EDS принимается,
только если эта запись новее известной ERP (сохранение в EDS, не дошедшее раньше).
Номер по обозначению не разбирается: обозначение — латиница и цифры, до 16 знаков (СЦ-5).
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Mapping, Optional

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.timezone import localdate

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
# Умолчание шаблона настраиваемого вида и ширина столбца номера (`app/services/numbering.py` EDS): негодное там ERP
# не принимает, иначе EDS молча пропустила бы значение, а экран показывал бы его сохранённым.
EDS_DEFAULT_TEMPLATES = {"import": "{label}-{year}-{seq:4}"}
NUMBER_WIDTH = 64
WORST_SEQ_DIGITS = 7
MAX_LABEL = 16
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
    if _worst_length(template) > NUMBER_WIDTH:
        raise _invalid(f"registry_templates.{kind}", "too_long")
    return template


def _worst_length(template: str) -> int:
    """Длина самого длинного номера по шаблону: обозначение 16 знаков, счётчик не короче `WORST_SEQ_DIGITS` цифр."""

    def part(match: "re.Match[str]") -> str:
        name = match.group(1)
        if name == "label":
            return "X" * MAX_LABEL
        if name in ("year", "yy"):
            return "2026" if name == "year" else "26"
        return "9" * max(int(name.split(":")[1]), WORST_SEQ_DIGITS)

    return len(_PART.sub(part, template))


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


def _this_year(row) -> Dict[str, list]:
    """Счётчики реестра EDS сбрасываются по календарному году (по времени компании)."""
    return (row.registry_label_history or {}).get(str(localdate().year), {})


def _holders(row, before: Mapping[str, str], label: str) -> set:
    """Виды, у которых обозначение было в этом году или есть сейчас."""
    return set(_this_year(row).get(label, [])) | {kind for kind, held in before.items() if held == label}


def _remember(row, before: Mapping[str, str], moved: Mapping[str, str]) -> None:
    """Записать в историю года и прежнее, и новое обозначение видов, у которых оно сменилось; прошлые годы не нужны."""
    if not moved:
        return
    year = {label: set(kinds) for label, kinds in _this_year(row).items()}
    for kind, label in moved.items():
        year.setdefault(before[kind], set()).add(kind)
        year.setdefault(label, set()).add(kind)
    row.registry_label_history = {str(localdate().year): {k: sorted(v) for k, v in year.items()}}


def registry_settings() -> Dict[str, Dict[str, str]]:
    """Заданные человеком значения по видам реестра: `{вид: {label?, template?}}`; неизвестное в хранилище отбрасывается."""
    from documents.models import DocumentNumberingScheme

    row = DocumentNumberingScheme.objects.filter(company__isnull=True).only("registry_settings").first()
    stored = (row.registry_settings if row else None) or {}
    return {k: dict(v) for k, v in stored.items() if k in REGISTRY_KINDS and isinstance(v, dict) and v}


def _accepted_at() -> Optional[datetime]:
    from documents.models import DocumentNumberingScheme

    row = DocumentNumberingScheme.objects.filter(company__isnull=True).only("registry_updated_at").first()
    return row.registry_updated_at if row else None


@transaction.atomic
def _publish(settings: Mapping[str, Mapping[str, str]], written_at: Optional[datetime] = None) -> None:
    """`written_at` — время записи, которой установлена настройка: по нему EDS отличает запоздавшее подтверждение прежней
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
    check_history: bool = False,
) -> bool:
    """Запись обозначений и шаблонов видов. Неизвестный вид, не латиница или негодный шаблон — `ValidationError`
    (ничего не сохраняется). `written_at` — время записи: запись старше уже принятой не применяется (`False`).
    Публикует снимок в той же транзакции, если что-то изменилось; `True` — изменилось. `check_history` — сохранение
    человеком: обозначение, побывавшее в этом году у другого вида, не даётся. Переносы из EDS записывают уже случившееся
    и не проверяются, но в историю попадают."""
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
        before = {kind: current.get(kind, {}).get("label", default) for kind, default in EDS_DEFAULT_LABELS.items()}
        changed = False
        for kind, parts in wanted.items():
            merged = {**current.get(kind, {}), **parts}
            if merged != current.get(kind):
                current[kind], changed = merged, True
        # Форма шлёт все обозначения разом: отказ стоит у тех видов, чьё обозначение меняли, а не у давнего владельца.
        moved = {
            kind: parts["label"]
            for kind, parts in wanted.items()
            if "label" in parts and parts["label"] != before[kind]
        }
        refused: Dict[str, str] = {}
        for kind, label in moved.items():
            if _label_taken(kind, current, label):
                refused[f"registry_labels.{kind}"] = "label_taken"
            elif check_history and (others := _holders(row, before, label) - {kind}):
                # Вид-прежний владелец — в самом коде причины: экран называет его в тексте отказа.
                refused[f"registry_labels.{kind}"] = f"label_used_by_{min(others)}"
        if refused:
            raise ValidationError(refused)
        stamp = written_at is not None and written_at != row.registry_updated_at
        if changed or stamp:
            row.registry_settings = current
            _remember(row, before, moved)
            if written_at is not None:
                row.registry_updated_at = written_at
            row.save(update_fields=["registry_settings", "registry_label_history", "registry_updated_at", "updated_at"])
        if changed:
            _publish(registry_settings(), row.registry_updated_at)
    return changed


def samples(year: int) -> Dict[str, str]:
    """Образец первого номера года для видов с заданным шаблоном: экран показывает сохранённый шаблон сразу, не дожидаясь,
    пока событие обновит копию EDS."""

    def first(template: str, label: str) -> str:
        def part(match: "re.Match[str]") -> str:
            name = match.group(1)
            if name == "label":
                return label
            if name in ("year", "yy"):
                return str(year) if name == "year" else f"{year % 100:02d}"
            return "1".zfill(int(name.split(":")[1]))

        return _PART.sub(part, template)

    return {
        kind: first(value["template"], value.get("label", EDS_DEFAULT_LABELS[kind]))
        for kind, value in registry_settings().items()
        if "template" in value
    }


def differs(labels: Mapping[str, str], templates: Mapping[str, str]) -> bool:
    """Меняет ли присланное действующую настройку (заданное, иначе умолчание EDS). Редактор шлёт обозначения всех видов
    разом: сохранение обозначений ERP не должно требовать права на реестр, пока реестр прежний."""
    stored = registry_settings()
    for part, sent, defaults in (("label", labels, EDS_DEFAULT_LABELS), ("template", templates, EDS_DEFAULT_TEMPLATES)):
        for kind, value in sent.items():
            current = stored.get(kind, {}).get(part, defaults.get(kind))
            if str(value).strip() != current:
                return True
    return False


def save_registry_settings(labels: Mapping[str, str], templates: Mapping[str, str]) -> bool:
    """Сохранение человеком («Настройки · Нумерация»). Время записи растёт строго: по нему EDS отличает позднее событие
    от запоздавшего, а ERP — снимок EDS с несостоявшейся записью от устаревшего."""
    with transaction.atomic():
        previous = _row(lock=True).registry_updated_at
        moment = datetime.now(timezone.utc)
        if previous is not None and moment <= previous:
            moment = previous + timedelta(microseconds=1)
        return set_registry_settings(labels, templates, written_at=moment, check_history=True)


def resend_if_differs(registry: Mapping[str, Mapping[str, Any]]) -> bool:
    """Копия EDS (из её снимка) расходится с настройкой ERP — отправить настройку ещё раз с тем же временем записи, чтобы
    копия выправилась. Чего в снимке нет, то у EDS по умолчанию. Зациклиться нечему: EDS шлёт снимок только при старте
    воркера, а не в ответ на событие. `True` — отправлено."""
    defaults = {"label": EDS_DEFAULT_LABELS, "template": EDS_DEFAULT_TEMPLATES}
    with transaction.atomic():
        row = _row(lock=True)
        settings = registry_settings()
        for kind, parts in settings.items():
            seen = (registry or {}).get(kind)
            seen = seen if isinstance(seen, Mapping) else {}
            if any(seen.get(part, defaults[part].get(kind)) != value for part, value in parts.items()):
                _publish(settings, row.registry_updated_at)
                return True
    return False


def apply_snapshot(registry: Mapping[str, Mapping[str, Any]], written_at: datetime) -> bool:
    """Снимок EDS в режиме `apply`: запись настройки в EDS — значения кладутся как есть, только если она новее уже
    принятой (равное время — та же запись: её значения здесь уже есть или заменены присланными ERP). Негодное значение или вид, обозначение которого занято, пропускается, остальное принимается. `True` — изменилось.
    """
    accepted_at = _accepted_at()
    if accepted_at is not None and written_at <= accepted_at:
        return False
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
        before = {kind: current.get(kind, {}).get("label", default) for kind, default in EDS_DEFAULT_LABELS.items()}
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
            moved = {
                kind: parts["label"]
                for kind, parts in accepted.items()
                if "label" in parts and parts["label"] != before[kind]
            }
            _remember(row, before, moved)
            row.save(update_fields=["registry_settings", "registry_label_history", "updated_at"])
            _publish(registry_settings(), row.registry_updated_at)
    return bool(accepted)
