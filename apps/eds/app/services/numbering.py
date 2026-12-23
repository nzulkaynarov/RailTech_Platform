"""Нумерация реестра EDS (runbook волны 12 §2.1; CONVENTIONS.md §2 п. 6).

Счётчик — строка на (тип, год) в `number_counters` под `SELECT … FOR UPDATE` в той же транзакции, что и создание
документа: параллельные запросы встают в очередь на строке, откат возвращает счётчик — пропусков нет. Выданный номер
обратно не возвращается: отменённый документ остаётся в реестре. Год — по `Asia/Tashkent`.

Обозначения видов (задача «Н», решение владельца 2026-11-13) задаёт владелец в «Настройки · Нумерация»
(`number_labels`); только латиница и цифры, номер одинаков на всех языках. Номер выдан раз и остаётся прежним, пока
его не перенумеровали разово (`python -m app renumber-latin`, СЦ-5: ВХ-104/26 → IN-104/26); прежний номер хранится в
`previous_number` и находится поиском. Код не разбирает номер по обозначению — номер непрозрачен.

Шаблон номера (ADR-0034 §2, ИМП-1) хранится рядом с обозначением (`number_labels.template`) и правится в настройках:
`{label}` — обозначение, `{year}` — год из четырёх цифр, `{yy}` — две цифры, `{seq:N}` — счётчик года с нулями
до N знаков
(ровно один раз); правится только у вида `import`. Строки нет — умолчание вида из `DEFAULT_TEMPLATES`, оно
воспроизводит прежние форматы.
"""

import re
from datetime import datetime
from enum import StrEnum

from sqlalchemy import exists, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.clock import company_year
from app.errors import invalid_fields
from app.models import ApprovalRoute, Document, Import, Letter, NumberCounter, NumberLabel


class NumberKind(StrEnum):
    LETTER_IN = "letter_in"  # IN-NNN/ГГ
    OUTGOING = "outgoing"  # OUT-NNN/ГГ: письмо при отправке и КП при одобрении — один счётчик
    MEMO = "memo"  # MEMO-ГГГГ/NNN
    APPLICATION = "application"  # APP-ГГГГ/NNN
    REPORT = "report"  # REP-ГГГГ/NNN
    IMPORT = "import"  # IMP-ГГГГ-NNNN (ADR-0034); части письма — с окончанием /1, /2


DEFAULT_LABELS: dict[NumberKind, str] = {
    NumberKind.LETTER_IN: "IN",
    NumberKind.OUTGOING: "OUT",
    NumberKind.MEMO: "MEMO",
    NumberKind.APPLICATION: "APP",
    NumberKind.REPORT: "REP",
    NumberKind.IMPORT: "IMP",
}
# Умолчания шаблонов: IN-104/26, OUT-082/26, MEMO-2026/031, IMP-2026-0012. Меняет владелец в настройках.
DEFAULT_TEMPLATES: dict[NumberKind, str] = {
    NumberKind.LETTER_IN: "{label}-{seq:3}/{yy}",
    NumberKind.OUTGOING: "{label}-{seq:3}/{yy}",
    NumberKind.MEMO: "{label}-{year}/{seq:3}",
    NumberKind.APPLICATION: "{label}-{year}/{seq:3}",
    NumberKind.REPORT: "{label}-{year}/{seq:3}",
    NumberKind.IMPORT: "{label}-{year}-{seq:4}",
}
# Обозначение — только латиница и цифры (СЦ-5): один алфавит на всех языках, номер читается и ищется одинаково
_LABEL = re.compile(r"^[A-Z0-9]{1,16}$")
# Шаблон: известные части и разделители `- / .`; без пробелов и букв вне частей (номер читается и ищется одинаково).
_TOKEN = re.compile(r"\{(label|year|yy|seq:([1-9]))\}")
_TEMPLATE_REST = re.compile(r"^[-/.]*$")
MAX_TEMPLATE = 64
MAX_LABEL = 16
# Счётчик года не обрезается до {seq:N}: N — только наименьшая ширина. Худший случай проверки — не меньше 7 цифр
# (10 миллионов номеров вида за год), иначе шаблон с {seq:1}, дополненный до ширины столбца, ломался бы на 10-м номере.
WORST_SEQ_DIGITS = 7
# Виды, шаблон которых правит владелец, и ширина столбца номера вида (imports.number — String(64)).
# Остальные виды — умолчание кода (хвост ИМП-1: letters.number и documents.number — String(32), нужен разбор ширины).
EDITABLE_TEMPLATES: dict[NumberKind, int] = {NumberKind.IMPORT: 64}


def check_template(template: str, width: int = 64) -> str | None:
    """Причина отказа шаблону или `None`: ровно один `{seq:N}`, `{year}` или `{yy}` (счётчик сбрасывается каждый год,
    без года номер повторится), только известные части и разделители, номер в худшем случае (обозначение 16 знаков,
    счётчик не короче `WORST_SEQ_DIGITS` цифр) влезает в `width` знаков столбца вида."""
    if len(template) > MAX_TEMPLATE:
        return "too_long"
    tokens = list(_TOKEN.finditer(template))
    if sum(1 for t in tokens if t.group(1).startswith("seq")) != 1:
        return "seq_required"
    if "{label}" not in template:
        return "label_required"
    rest = _TOKEN.sub("", template)
    if not _TEMPLATE_REST.fullmatch(rest):
        return "invalid_template"
    if "{year}" not in template and "{yy}" not in template:
        return "year_required"
    seq_width = next(int(t.group(2)) for t in tokens if t.group(1).startswith("seq"))
    worst = 10 ** max(seq_width, WORST_SEQ_DIGITS) - 1
    if len(render(template, 2026, worst, "X" * MAX_LABEL)) > width:
        return "too_long"
    return None


def render(template: str, year: int, value: int, label: str) -> str:
    def part(m: re.Match[str]) -> str:
        name = m.group(1)
        if name == "label":
            return label
        if name == "year":
            return str(year)
        if name == "yy":
            return f"{year % 100:02d}"
        return f"{value:0{int(m.group(2))}d}"

    return _TOKEN.sub(part, template)


def format_number(
    kind: NumberKind, year: int, value: int, label: str | None = None, template: str | None = None
) -> str:
    return render(template or DEFAULT_TEMPLATES[kind], year, value, label or DEFAULT_LABELS[kind])


async def labels(session: AsyncSession) -> dict[NumberKind, str]:
    """Действующие обозначения всех видов: заданные владельцем поверх умолчаний."""
    rows = (await session.execute(select(NumberLabel.kind, NumberLabel.label))).all()
    stored: dict[str, str] = {kind: label for kind, label in rows}  # noqa: C416 — строки Row, не пары
    return {kind: stored.get(kind.value) or default for kind, default in DEFAULT_LABELS.items()}


async def templates(session: AsyncSession) -> dict[NumberKind, str]:
    """Действующие шаблоны всех видов: заданные владельцем поверх умолчаний."""
    rows = (await session.execute(select(NumberLabel.kind, NumberLabel.template))).all()
    stored: dict[str, str | None] = {kind: template for kind, template in rows}  # noqa: C416 — строки Row, не пары
    return {
        kind: (stored.get(kind.value) if kind in EDITABLE_TEMPLATES else None) or default
        for kind, default in DEFAULT_TEMPLATES.items()
    }


def examples(
    current: dict[NumberKind, str], moment: datetime, shapes: dict[NumberKind, str] | None = None
) -> list[tuple[NumberKind, str, str, str]]:
    """(вид, обозначение, шаблон, образец первого номера года) — для образца в редакторе."""
    year = company_year(moment)
    shapes = shapes or DEFAULT_TEMPLATES
    return [
        (kind, label, shapes[kind], format_number(kind, year, 1, label, shapes[kind]))
        for kind, label in current.items()
    ]


async def allocate(session: AsyncSession, kind: NumberKind, moment: datetime) -> str:
    """Выдать следующий номер типа за год момента. Вызывать в транзакции создания документа. Номер, уже записанный в
    реестр (обозначение переходило от вида к виду, а счётчики у видов свои), не выдаётся — берётся следующий."""
    year = company_year(moment)
    # Первая выдача года: строки ещё нет — параллельные вставки не падают, проигравший ждёт и берёт блокировку ниже.
    await session.execute(
        insert(NumberCounter).values(kind=kind.value, year=year, last_value=0).on_conflict_do_nothing()
    )
    counter = (
        await session.execute(
            select(NumberCounter)
            .where(NumberCounter.kind == kind.value, NumberCounter.year == year)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    current = (await labels(session))[kind]
    shape = (await templates(session))[kind]
    while True:
        counter.last_value += 1
        number = format_number(kind, year, counter.last_value, current, shape)
        if not await _issued(session, number):
            break
    await session.flush()
    width = EDITABLE_TEMPLATES.get(kind)
    if width is not None and len(number) > width:
        # Последняя защита: понятный отказ вместо 500 от базы; транзакция откатывается вместе со счётчиком.
        raise invalid_fields(
            "Номер по шаблону длиннее допустимого. Сократите шаблон в «Настройки · Нумерация».", number="too_long"
        )
    return number


async def _issued(session: AsyncSession, number: str) -> bool:
    """Есть ли номер в реестре, включая прежние (до перенумерации). Блокировка на саму строку номера держится до конца
    транзакции: вид, только что получивший обозначение другого, дождётся его незафиксированной выдачи."""
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"number:{number}"})
    columns = (
        Letter.number,
        Letter.previous_number,
        Document.number,
        Document.previous_number,
        ApprovalRoute.outgoing_number,
        Import.number,
        Import.previous_number,
    )
    return bool(await session.scalar(select(or_(*(exists().where(column == number) for column in columns)))))


# SET-01: настройку пишет только ERP. Событие `erp.numbering.updated` — снимок видов, заданных человеком;
# `number_labels` — копия для выдачи номера (работает при недоступной ERP). Применяются присланные виды, остальные не
# трогаются.
async def apply_erp_registry(
    session: AsyncSession, registry: dict[str, dict[str, str]], moment: datetime
) -> list[NumberKind]:
    """Записать в копию значения из события ERP. Негодное (обозначение занято другим видом, шаблон вне правил вида)
    пропускается и не мешает остальным; строка, записанная более поздним событием, не перезаписывается.
    Обозначения сверяются по итогу всего снимка: два вида могут обменяться ими за одно сохранение.
    Возвращает виды, у которых что-то записано. Выданные номера не меняются.

    События обрабатываются параллельно, поэтому вся копия применяется под одной блокировкой до конца транзакции
    (занятость обозначения сверяется между видами, блокировки строк мало), а запись строки дополнительно сверяет
    `source_at`."""
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('numbering.registry', 0))"))
    current = await labels(session)
    rows = {row.kind: row for row in (await session.execute(select(NumberLabel))).scalars()}
    sent_labels: dict[NumberKind, str] = {}
    plan: dict[NumberKind, dict[str, str]] = {}
    for key, parts in registry.items():
        try:
            kind = NumberKind(key)
        except ValueError:
            continue
        row = rows.get(kind.value)
        if row is not None and row.source_at is not None and row.source_at > moment:
            continue
        label = parts.get("label")
        if label is not None and _LABEL.fullmatch(label):
            sent_labels[kind] = label
        template = parts.get("template")
        width = EDITABLE_TEMPLATES.get(kind)
        if template is not None and width is not None and check_template(template, width) is None:
            plan.setdefault(kind, {})["template"] = template
    for kind, label in _without_clashes(current, sent_labels).items():
        plan.setdefault(kind, {})["label"] = label
    for kind, values in plan.items():
        await session.execute(
            insert(NumberLabel)
            .values(kind=kind.value, **{"label": current[kind], **values, "source_at": moment})
            .on_conflict_do_update(
                index_elements=[NumberLabel.kind],
                set_={**values, "source_at": moment},
                where=or_(NumberLabel.source_at.is_(None), NumberLabel.source_at <= moment),
            )
        )
    await session.flush()
    return list(plan)


def _without_clashes(current: dict[NumberKind, str], sent: dict[NumberKind, str]) -> dict[NumberKind, str]:
    """Присланные обозначения без тех, что в итоге совпали бы с обозначением другого вида (без учёта регистра)."""
    accepted = dict(sent)
    while True:
        final = {**current, **accepted}
        clashing = next(
            (k for k, v in accepted.items() if any(v.casefold() == o.casefold() for q, o in final.items() if q != k)),
            None,
        )
        if clashing is None:
            return accepted
        del accepted[clashing]


async def configured_registry(session: AsyncSession) -> dict[str, dict[str, str]]:
    """Что в копии отличается от умолчаний (в том числе заданное здесь до переезда записи в ERP): снимок для разового
    переноса `if_absent`."""
    out: dict[str, dict[str, str]] = {}
    for row in (await session.execute(select(NumberLabel).order_by(NumberLabel.kind))).scalars():
        try:
            kind = NumberKind(row.kind)
        except ValueError:
            continue
        values: dict[str, str] = {}
        if row.label != DEFAULT_LABELS[kind]:
            values["label"] = row.label
        if row.template and kind in EDITABLE_TEMPLATES and row.template != DEFAULT_TEMPLATES[kind]:
            values["template"] = row.template
        if values:
            out[kind.value] = values
    return out


async def last_written_registry(session: AsyncSession) -> tuple[dict[str, dict[str, str]], datetime] | None:
    """Строки с известным временем записи и самое позднее из этих времён; `None` — таких строк нет. Равные умолчаниям
    входят: возврат к умолчанию — тоже запись. ERP принимает снимок, только если это время новее известного ей."""
    out: dict[str, dict[str, str]] = {}
    latest: datetime | None = None
    query = select(NumberLabel).where(NumberLabel.source_at.is_not(None)).order_by(NumberLabel.kind)
    for row in (await session.execute(query)).scalars():
        try:
            kind = NumberKind(row.kind)
        except ValueError:
            continue
        values = {"label": row.label}
        if row.template and kind in EDITABLE_TEMPLATES:
            values["template"] = row.template
        out[kind.value] = values
        if row.source_at is not None and (latest is None or row.source_at > latest):
            latest = row.source_at
    return (out, latest) if latest is not None else None
