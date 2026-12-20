#!/usr/bin/env python3
"""Сторож реестра программ (docs/PROGRAMS.md): таблица цела, состояния из набора, даты решений есть в DECISIONS,
в «Не сейчас» (docs/LATER.md) нет принятых программ без возврата, числа «Счётчик» совпадают с базой счётчиков.

    python scripts/ratchets/programs_guard.py

Только stdlib. Код выхода 1, если есть хоть одно замечание вида «PROGRAMS: …».
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import counters as C  # noqa: E402

ROOT = C.ROOT
COLUMNS = ["Порядок", "Код", "Программа (решение)", "Что должно появиться", "Сделано", "Осталось", "Счётчик", "Состояние", "Срок (оценка)"]
STATES = ("в работе", "ждёт владельца", "стоит", "закрыта")
ISO = re.compile(r"\d{4}-\d{2}-\d{2}")
MANUAL = "(вручную, сверяется по пятницам)"
DECISIONS_REF = re.compile(r"DECISIONS\s+\d{4}-\d{2}-\d{2}")


def parse_table(text: str, header_first: str = "| Порядок") -> tuple[list[str], list[list[str]]]:
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.startswith(header_first)), None)
    if start is None:
        return [], []
    cells = lambda ln: [c.strip() for c in ln.strip().strip("|").split("|")]  # noqa: E731
    header = cells(lines[start])
    rows = []
    for ln in lines[start + 2 :]:
        if not ln.startswith("|"):
            break
        rows.append(cells(ln))
    return header, rows


def decision_dates(text: str) -> set[str]:
    return set(re.findall(r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|", text, re.M))


def program_name(cell: str) -> str:
    return re.sub(r"\s*\(.*$", "", re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cell)).strip()


def check_table(programs: str, decisions: str, baseline: dict, registry: dict[str, str] | None = None) -> list[str]:
    """registry: счётчик -> (подпись); по умолчанию из counters.COUNTERS. Возвращает замечания."""
    problems: list[str] = []
    header, rows = parse_table(programs)
    if header != COLUMNS:
        return [f"PROGRAMS: заголовок таблицы реестра изменён: ждали {COLUMNS}, есть {header}"]
    dates = decision_dates(decisions)
    seen: dict[str, list[str]] = {}
    for row in rows:
        code = row[1] if len(row) > 1 else "?"
        if len(row) != len(COLUMNS):
            problems.append(f"PROGRAMS: строка {code}: {len(row)} колонок вместо {len(COLUMNS)}")
            continue
        for name, cell in zip(COLUMNS, row):
            if not cell or cell in ("…", "TBD"):
                problems.append(f"PROGRAMS: строка {code}: не заполнена колонка «{name}»")
        seen[code] = row
        state = row[7]
        if not state.startswith(STATES):
            problems.append(f"PROGRAMS: строка {code}: состояние «{state}» не из набора {', '.join(STATES)}")
        elif state.startswith("стоит") and not re.match(r"стоит с \d{4}-\d{2}-\d{2}", state):
            problems.append(f"PROGRAMS: строка {code}: «стоит» без даты «стоит с ГГГГ-ММ-ДД»")
        found = ISO.findall(row[2])
        if not found:
            problems.append(f"PROGRAMS: строка {code}: в колонке «Программа» нет даты решения")
        for d in found:
            if d not in dates:
                problems.append(f"PROGRAMS: строка {code}: даты решения {d} нет в docs/DECISIONS.md")
    # числа «Счётчик» — как в базе счётчиков
    for c in C.COUNTERS:
        if c.registry is None:
            continue
        row = seen.get(c.program)
        if row is None:
            problems.append(f"PROGRAMS: нет строки программы {c.program} для счётчика {c.name}")
            continue
        m = re.search(re.escape(c.registry) + r"\s+—\s+(\d+)", row[6])
        entry = baseline["counters"].get(c.name)
        if m is None:
            problems.append(f"PROGRAMS: в колонке «Счётчик» строки {c.program} нет «{c.registry} — N»: обнови PROGRAMS.md")
        elif entry is not None and int(m.group(1)) != entry["value"]:
            problems.append(
                f"PROGRAMS: «{c.registry}» в {c.program} — {m.group(1)}, в базе счётчиков {entry['value']} ({c.name}): обнови PROGRAMS.md"
            )
    # каждое число колонки «Счётчик» — либо счётчик (подпись и число совпали выше), либо пометка «вручную»
    labels = {c.program: [] for c in C.COUNTERS}
    for c in C.COUNTERS:
        if c.registry:
            labels[c.program].append(c.registry)
    for code, row in seen.items():
        for seg in (x.strip() for x in row[6].split(";")):
            if re.search(r"\d", seg) and MANUAL not in seg and not any(seg.startswith(lab) for lab in labels.get(code, [])):
                problems.append(
                    f"PROGRAMS: строка {code}: число «{seg}» в колонке «Счётчик» не считается машиной: заведи счётчик или пометь «{MANUAL}»"
                )
    return problems


def program_names(programs: str) -> list[str]:
    """Имена, по которым программу узнают в «Не сейчас»: код, полное имя и синонимы — фразы в «ёлочках» из колонки названия
    («Один блок «Похоже на»» → «Похоже на»). Короче четырёх знаков не берём: такие совпадения случайны."""
    _, rows = parse_table(programs)
    names: list[str] = []
    for row in rows:
        if len(row) > 2:
            plain = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", row[2])
            names += [row[1], program_name(row[2])]
            names += re.findall(r"«([^»]+)»", re.sub(r"\s*\(.*$", "", plain))
    return [n for n in dict.fromkeys(names) if len(n) >= 4]


def check_later(later: str, programs: str) -> list[str]:
    """Строки таблиц «Не сейчас», называющие программу (код, имя или синоним), — только со ссылкой на DECISIONS и датой возврата."""
    names = program_names(programs)
    problems = []
    for ln in later.splitlines():
        if not ln.startswith("|") or ln.startswith("|---"):
            continue
        hit = next((n for n in names if n.lower() in ln.lower()), None)
        if hit and not (DECISIONS_REF.search(ln) and len(set(ISO.findall(ln))) >= 2):  # дата строки DECISIONS и дата возврата
            problems.append(
                f"PROGRAMS: docs/LATER.md называет программу «{hit}» без ссылки на строку DECISIONS с датой возврата "
                f"(отложить принятую программу можно только «да» владельца): {ln[:90]}…"
            )
    return problems


def main() -> int:
    programs = (ROOT / "docs/PROGRAMS.md").read_text(encoding="utf-8")
    decisions = (ROOT / "docs/DECISIONS.md").read_text(encoding="utf-8")
    later = (ROOT / "docs/LATER.md").read_text(encoding="utf-8")
    baseline = json.loads((Path(__file__).resolve().parent / "baseline.json").read_text(encoding="utf-8"))
    problems = check_table(programs, decisions, baseline) + check_later(later, programs)
    for p in problems:
        print(p)
    print("programs_guard: OK" if not problems else f"programs_guard: {len(problems)} замечаний")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
