#!/usr/bin/env python3
"""Счётчики-«храповики» принятых программ: считает всё, сравнивает с базой, рост — красный.

    python scripts/ratchets/check.py             # проверка (секунды, без сети и сборок)
    python scripts/ratchets/check.py --update   # понизить базу до сегодняшних чисел (повысить команда не умеет)
    python scripts/ratchets/check.py --list     # таблица «счётчик -> число -> как считается»

База — baseline.json рядом. Повысить значение можно только правкой файла вручную и строкой `raised_because`
с ссылкой на строку DECISIONS вида «DECISIONS 2026-12-12: …» (дата должна быть в docs/DECISIONS.md); без причины
повышенную базу красит и сама проверка, сравнивая файл с базовой веткой (`--base-ref`, по умолчанию origin/main).
Только stdlib.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import counters as C  # noqa: E402

ROOT = C.ROOT
BASELINE = Path(__file__).resolve().parent / "baseline.json"
UPDATE_CMD = "python scripts/ratchets/check.py --update"
REASON_RX = re.compile(r"DECISIONS (\d{4}-\d{2}-\d{2})")


def load_baseline(path: Path = BASELINE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def baseline_at_ref(ref: str) -> dict | None:
    """База в базовой ветке; None, если ветки или файла там нет (чистый клон, первый PR механизма)."""
    rel = BASELINE.relative_to(ROOT).as_posix()
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{rel}"], capture_output=True, text=True)
    return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None


def decision_dates() -> set[str]:
    text = (ROOT / "docs/DECISIONS.md").read_text(encoding="utf-8")
    return set(re.findall(r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|", text, re.M))


REASON_KEYS = ("raised_because", "redefined_because")


def validate_reasons(base: dict, dates: set[str]) -> list[str]:
    """Каждая `raised_because` / `redefined_because` (и причина удаления счётчика) ссылается на строку DECISIONS из журнала."""
    bad = []
    entries = {**base["counters"], **{f"{n} (удалён)": {"raised_because": r} for n, r in base.get("removed", {}).items()}}
    for name, entry in entries.items():
        for key in REASON_KEYS:
            if key not in entry:
                continue
            m = REASON_RX.search(str(entry[key]))
            if not m or m.group(1) not in dates:
                bad.append(f"{name}: {key} без ссылки на строку DECISIONS «DECISIONS ГГГГ-ММ-ДД: …», которая есть в журнале")
    return bad


def compare(current: dict[str, C.Result], base: dict) -> tuple[list[str], list[str]]:
    """(красное, подсказки об уменьшении)."""
    red, notes = [], []
    by_name = {c.name: c for c in C.COUNTERS}
    for name, (value, items) in current.items():
        entry = base["counters"].get(name)
        c = by_name[name]
        if entry is None:
            red.append(f"{name}: нет базового значения — {UPDATE_CMD} заведёт его при добавлении счётчика")
            continue
        old = entry["value"]
        known = entry.get("items") or {}
        fresh = sorted(p for p, n in (items or {}).items() if p not in known or n > known[p])
        where = f" (новые места: {', '.join(fresh)})" if fresh else ""
        if value > old:
            red.append(f"{name} вырос с {old} до {value}{where}: {c.fix}")
        elif fresh:
            red.append(f"{name}: новые места {', '.join(fresh)}: {c.fix}")
        if value < old:
            notes.append(f"{name} уменьшился с {old} до {value}: обнови базу командой {UPDATE_CMD}")
    for name in base["counters"]:
        if name not in current:
            red.append(f"{name}: есть в базе, но счётчика нет в counters.py — удалите запись из baseline.json")
    return red, notes


def raised_without_reason(base: dict, ref_base: dict | None) -> list[str]:
    if ref_base is None:
        return []
    out = []
    for name, entry in base["counters"].items():
        old = ref_base["counters"].get(name)
        if old is not None and entry["value"] > old["value"] and "raised_because" not in entry:
            out.append(
                f"{name}: база повышена с {old['value']} до {entry['value']} без `raised_because` "
                f"(ссылка на строку DECISIONS) — повышение базы допустимо только с причиной"
            )
    return out


def removed_without_reason(base: dict, ref_base: dict | None) -> list[str]:
    """Счётчик есть в базе базовой ветки, а в базе PR его нет — удаление счётчика считается ослаблением."""
    if ref_base is None:
        return []
    return [
        f"{name}: счётчик удалён из baseline.json без причины — строка `removed` с `DECISIONS ГГГГ-ММ-ДД: …` (удаление счётчика — ослабление меры)"
        for name in ref_base["counters"]
        if name not in base["counters"] and name not in base.get("removed", {})
    ]


def _ref_counters(ref: str):
    """Модуль counters.py из базовой ветки (None, если файла там нет или он не отличается от текущего)."""
    rel = (Path(__file__).resolve().parent / "counters.py").relative_to(ROOT).as_posix()
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{rel}"], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip() or r.stdout == (ROOT / rel).read_text(encoding="utf-8"):
        return None
    import importlib.util
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "counters_ref.py"
        path.write_text(r.stdout, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("counters_ref", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["counters_ref"] = mod
        spec.loader.exec_module(mod)
        mod.ROOT = C.ROOT
        mod.tracked.cache_clear()
        return mod


def weakened_counters(base: dict, ref_base: dict | None, ref: str, ref_mod=None, current: dict | None = None) -> list[str]:
    """PR меняет counters.py: дерево PR считается и прежним способом (версия из базовой ветки), и новым.

    Красное: рост по прежнему способу; новый способ на том же дереве даёт меньше прежнего без НОВОЙ причины
    `redefined_because` (признак сузили, каталог исключили). Сравнение идёт между способами подсчёта, а не с базой:
    ослабление не проходит, даже если базу понизят отдельным, следующим PR. Причина, которая уже стоит в базовой
    ветке, не считается: каждое изменение способа подсчёта объясняется заново."""
    if ref_base is None:
        return []
    mod = ref_mod if ref_mod is not None else _ref_counters(ref)
    if mod is None:
        return []
    now = current if current is not None else C.compute_all()
    out = []
    for c in mod.COUNTERS:
        old_base = ref_base["counters"].get(c.name)
        if old_base is None:
            continue
        try:
            old_value, _ = c.compute()
        except Exception as exc:  # старый способ мог опираться на файлы, которых больше нет
            out.append(f"{c.name}: прежний способ подсчёта не отработал ({exc!r})")
            continue
        if old_value > old_base["value"]:
            out.append(f"{c.name} вырос с {old_base['value']} до {old_value} по прежнему способу подсчёта (counters.py из {ref}): {c.fix}")
        if c.name not in now:
            continue  # удаление счётчика ловит removed_without_reason
        new_value = now[c.name][0]
        entry = base["counters"].get(c.name) or {}
        reason = entry.get("redefined_because")
        fresh_reason = bool(reason) and reason != old_base.get("redefined_because")
        if new_value < old_value and not fresh_reason:
            out.append(
                f"{c.name}: способ подсчёта изменён так, что считает меньше (прежний способ даёт {old_value}, новый — {new_value}) — "
                f"изменение счётчика допустимо только с новой строкой `redefined_because` («DECISIONS ГГГГ-ММ-ДД: …») в baseline.json"
            )
    return out


def update(current: dict[str, C.Result], base: dict) -> tuple[dict, list[str]]:
    """Понижает базу; повысить не умеет. Новый счётчик заводится на сегодняшнем значении."""
    refused = []
    for name, (value, items) in current.items():
        entry = base["counters"].get(name)
        if entry is None:
            base["counters"][name] = _entry(value, items)
            continue
        known = entry.get("items") or {}
        if value > entry["value"] or (items is not None and any(p not in known or n > known[p] for p, n in items.items())):
            refused.append(f"{name}: рост базу не повышает — исправьте код или правьте baseline.json вручную с raised_because")
            continue
        kept = {k: entry[k] for k in REASON_KEYS if k in entry and (k == "redefined_because" or value == entry["value"])}
        base["counters"][name] = {**_entry(value, items), **kept}
    return base, refused


def _entry(value: int, items: dict[str, int] | None) -> dict:
    return {"value": value, **({"items": dict(sorted(items.items()))} if items is not None else {})}


def dump(base: dict) -> str:
    base["counters"] = dict(sorted(base["counters"].items()))
    return json.dumps(base, ensure_ascii=False, indent=2) + "\n"


def run(base_ref: str | None = "origin/main") -> tuple[list[str], list[str]]:
    base = load_baseline()
    current = C.compute_all()
    red, notes = compare(current, base)
    red += validate_reasons(base, decision_dates())
    if base_ref:
        ref_base = baseline_at_ref(base_ref)
        red += raised_without_reason(base, ref_base)
        red += removed_without_reason(base, ref_base)
        red += weakened_counters(base, ref_base, base_ref, current=current)
    return red, notes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true", help="понизить базу до сегодняшних чисел")
    ap.add_argument("--list", action="store_true", help="показать таблицу счётчиков")
    ap.add_argument("--base-ref", default="origin/main", help="ветка, с базой которой сверяется повышение (пусто — не сверять)")
    args = ap.parse_args(argv)
    if args.list:
        cur = C.compute_all()
        print("| Счётчик | Программа | Число | Как считается |\n|---|---|---|---|")
        for c in C.COUNTERS:
            print(f"| {c.name} | {c.program} | {cur[c.name][0]} | {c.how} |")
        return 0
    if args.update:
        base = load_baseline() if BASELINE.exists() else {"schema_version": 1, "counters": {}}
        base, refused = update(C.compute_all(), base)
        BASELINE.write_text(dump(base), encoding="utf-8")
        for line in refused:
            print(f"RATCHET: {line}")
        print("ratchets: база обновлена" if not refused else "ratchets: база обновлена частично")
        return 1 if refused else 0
    red, notes = run(args.base_ref or None)
    for line in notes:
        print(f"ratchets: {line}")
    for line in red:
        print(f"RATCHET: {line}")
    print("ratchets: OK" if not red else f"ratchets: {len(red)} RATCHET")
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
