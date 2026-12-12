"""Счётчики-«храповики» программ и сторож реестра программ (scripts/ratchets/, docs/PROGRAMS.md).

Рост каждого вида счётчика краснит, уменьшение зелёное с подсказкой, повышение базы без причины краснит,
строка программы без состояния краснит. Дерево подменяется в памяти (tracked/read), файлов тест не пишет.
"""

import contextlib
import copy
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

RATCHETS = Path(__file__).resolve().parents[1] / "ratchets"
sys.path.insert(0, str(RATCHETS))

import check  # noqa: E402
import counters as C  # noqa: E402
import programs_guard as pg  # noqa: E402

BASE = check.load_baseline()
REAL_TRACKED = C.tracked()
REAL_READ = C.read


def grow(name: str, extra: dict[str, str] | None = None, read: dict[str, str] | None = None, **patches) -> list[str]:
    """Подсчёт на дереве с добавленными в память файлами `extra`; возвращает красное по счётчику `name`."""
    extra = extra or {}
    read = {**extra, **(read or {})}
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(C, "tracked", lambda: REAL_TRACKED + tuple(extra)))
        stack.enter_context(mock.patch.object(C, "read", lambda p: read[p] if p in read else REAL_READ(p)))
        for attr, value in patches.items():
            stack.enter_context(mock.patch.object(C, attr, value))
        counter = next(c for c in C.COUNTERS if c.name == name)
        red, _ = check.compare({name: counter.compute()}, {"counters": {name: BASE["counters"][name]}})
    return [r for r in red if r.startswith(name)]


class GrowthTurnsRed(unittest.TestCase):
    def assertRed(self, red: list[str], grew: bool = True) -> None:
        self.assertTrue(red, "рост счётчика не покраснил")
        if grew:
            self.assertRegex(red[0], r"вырос с \d+ до \d+: .+; уменьшение — обнови базу командой python scripts/ratchets/check\.py --update")

    def test_real_tree_matches_baseline(self) -> None:
        red, _ = check.run(base_ref=None)
        self.assertEqual(red, [])

    # DATA-MODEL
    def test_free_text_mark(self) -> None:
        p = "packages/contracts/openapi/zz_probe.yaml"
        self.assertRed(grow("free-text-marks", {p: "a:\n  x-free-text: потому что\n"}))

    def test_allowlists(self) -> None:
        for name, path in (("allowlist-contracts", "packages/contracts/records-not-text-allowlist.json"),
                           ("allowlist-screens", "apps/platform/web/ui-guards/records-allowlist.json")):
            more = json.dumps(json.loads(REAL_READ(path)) + [{"x": 1}])
            self.assertRed(grow(name, read={path: more}))

    def test_as_is_columns_and_tables(self) -> None:
        path = "packages/contracts/data-model/as-is/summary.json"
        for name, system, key in (("text-record-columns-crm", "crm", "text_record_columns"), ("text-record-columns-erp", "erp", "text_record_columns"),
                                  ("text-record-columns-eds", "eds", "text_record_columns"), ("tables-as-is", None, "tables")):
            data = json.loads(REAL_READ(path))
            (data["systems"][system] if system else data["total"])[key] += 1
            self.assertRed(grow(name, read={path: json.dumps(data)}))

    # ACCESS
    def test_access_pages_and_admin_checks(self) -> None:
        reg = "apps/platform/web/src/modules/admin/settingsRegistry.ts"
        self.assertRed(grow("access-settings-pages", read={reg: REAL_READ(reg) + '\n    group: "people",\n'}))
        p = "apps/crm/backend/app/zz_probe/x.py"
        self.assertRed(grow("access-admin-role-checks", {p: 'if role.code == "ADMIN":\n    pass\n'}))

    def test_admin_check_new_file_is_red_even_if_total_not_grown(self) -> None:
        # другое место, то же число: файл переименован — проверка по путям краснит
        items = dict(BASE["counters"]["access-admin-role-checks"]["items"])
        old = next(iter(items))
        moved = {("apps/crm/backend/app/zz_moved.py" if k == old else k): v for k, v in items.items()}
        red, _ = check.compare({"access-admin-role-checks": (BASE["counters"]["access-admin-role-checks"]["value"], moved)},
                               {"counters": {"access-admin-role-checks": BASE["counters"]["access-admin-role-checks"]}})
        self.assertTrue(any("новые места" in r and "zz_moved.py" in r for r in red))

    # списки файлов: IMPORT, AI-CLIENT, TEMPLATES, SIMILAR
    def test_explicit_lists(self) -> None:
        for name, attr in (("import-entries", "IMPORT_ENTRIES"), ("ai-clients", "AI_CLIENTS"), ("pii-masks", "PII_MASKS"),
                           ("template-editors", "TEMPLATE_EDITORS"), ("substitution-syntaxes", "SUBSTITUTION_SYNTAXES"),
                           ("similar-blocks", "SIMILAR_BLOCKS")):
            self.assertRed(grow(name, **{attr: [*getattr(C, attr), "README.md"]}), grew=True)

    def test_explicit_list_ignores_missing_files(self) -> None:
        # удалили файл — счётчик падает, имя в списке не считается
        with mock.patch.object(C, "IMPORT_ENTRIES", [*C.IMPORT_ENTRIES, "no/such/file.py"]):
            self.assertEqual(C.existing(C.IMPORT_ENTRIES)[0], BASE["counters"]["import-entries"]["value"])

    def test_mail_template_files(self) -> None:
        self.assertRed(grow("mail-template-files", {"apps/erp/backend/templates/emails/zz_probe.txt": "x"}))

    # DOC-REGISTRY
    def test_old_pdf_render(self) -> None:
        self.assertRed(grow("old-pdf-render", {"apps/erp/backend/crm/zz_probe.py": "from weasyprint import HTML\n"}))

    # UI-STANDARD
    def test_ui_counters(self) -> None:
        css = "apps/platform/web/src/modules/zz_probe/x.css"
        self.assertRed(grow("px-literals", {css: ".a { margin: 3px; }\n"}))
        self.assertRed(grow("css-lines-outside-shared", {css: ".a {}\n"}))
        tsx = "apps/platform/web/src/modules/zz_probe/X.tsx"
        self.assertRed(grow("inline-styles", {tsx: "export const X = () => <div style={{ top: 1 }} />;\n"}))
        self.assertRed(grow("antd-message-imports", {tsx: 'import { message } from "antd";\n'}))
        self.assertRed(grow("antd-message-imports", {tsx: "const { message } = App.useApp();\n"}))
        self.assertRed(grow("cabinet-text-sizes", {"apps/cabinet/src/zz_probe/X.tsx": '<p className="text-[13px]" />\n'}))

    def test_shared_css_and_notify_layer_do_not_count(self) -> None:
        self.assertEqual(grow("css-lines-outside-shared", {"apps/platform/web/src/shared/zz/x.css": ".a {}\n" * 50}), [])
        self.assertEqual(grow("antd-message-imports", {"apps/platform/web/src/shared/notify/Zz.tsx": 'import { message } from "antd";\n'}), [])

    # PROCESSES
    def test_process_additions(self) -> None:
        p = "docs/research/2026-11-21-processes-as-data/additions/zz_probe.md"
        self.assertRed(grow("process-additions", {p: "x"}))


class BaselineRules(unittest.TestCase):
    def setUp(self) -> None:
        self.base = {"counters": {"a": {"value": 5}}}
        counter = C.Counter("a", "X", "как", "что делать", lambda: (5, None))
        self._p = mock.patch.object(C, "COUNTERS", (counter,))
        self._p.start()

    def tearDown(self) -> None:
        self._p.stop()

    def test_decrease_is_green_with_hint(self) -> None:
        red, notes = check.compare({"a": (3, None)}, self.base)
        self.assertEqual(red, [])
        self.assertIn("уменьшился с 5 до 3", notes[0])
        self.assertIn("python scripts/ratchets/check.py --update", notes[0])

    def test_update_lowers_but_never_raises(self) -> None:
        lowered, refused = check.update({"a": (3, None)}, copy.deepcopy(self.base))
        self.assertEqual((lowered["counters"]["a"]["value"], refused), (3, []))
        kept, refused = check.update({"a": (9, None)}, copy.deepcopy(self.base))
        self.assertEqual(kept["counters"]["a"]["value"], 5)
        self.assertTrue(refused)

    def test_update_refuses_new_item_even_when_total_not_grown(self) -> None:
        base = {"counters": {"a": {"value": 2, "items": {"x.py": 1, "y.py": 1}}}}
        out, refused = check.update({"a": (2, {"x.py": 1, "z.py": 1})}, copy.deepcopy(base))
        self.assertTrue(refused)
        self.assertEqual(out["counters"]["a"]["items"], base["counters"]["a"]["items"])

    def test_raise_without_reason_is_red(self) -> None:
        ref = {"counters": {"a": {"value": 5}}}
        self.assertTrue(check.raised_without_reason({"counters": {"a": {"value": 7}}}, ref))
        ok = {"counters": {"a": {"value": 7, "raised_because": "DECISIONS 2026-12-12: причина"}}}
        self.assertEqual(check.raised_without_reason(ok, ref), [])
        self.assertEqual(check.raised_without_reason({"counters": {"a": {"value": 5}}}, ref), [])

    def test_raised_because_needs_decisions_row(self) -> None:
        dates = check.decision_dates()
        self.assertIn("2026-12-12", dates)
        for reason in ("просто нужно", "DECISIONS 2099-01-01: нет такой строки", "см. чат"):
            self.assertTrue(check.validate_reasons({"counters": {"a": {"value": 1, "raised_because": reason}}}, dates), reason)
        self.assertEqual(check.validate_reasons({"counters": {"a": {"value": 1, "raised_because": "DECISIONS 2026-12-12: x"}}}, dates), [])

    def test_baseline_in_repo_has_no_unexplained_raise_marks(self) -> None:
        self.assertEqual(check.validate_reasons(check.load_baseline(), check.decision_dates()), [])


DECISIONS = "| Дата | Решение | Где |\n|---|---|---|\n| 2026-12-02 | x | y |\n"
HEADER = "| " + " | ".join(pg.COLUMNS) + " |\n|" + "---|" * 9 + "\n"


def prog_row(code="TST", name="Программа (2026-12-02)", counter="— ", state="в работе") -> str:
    return f"| 1 | {code} | {name} | чт | сд | ос | {counter} | {state} | до 31.12 |\n"


class ProgramsGuard(unittest.TestCase):
    base = {"counters": {}}

    def check(self, rows: str, decisions: str = DECISIONS, baseline: dict | None = None) -> list[str]:
        with mock.patch.object(C, "COUNTERS", ()):
            return pg.check_table(HEADER + rows, decisions, baseline or self.base)

    def test_real_registry_is_green(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pg.main(), 0)

    def test_good_row(self) -> None:
        self.assertEqual(self.check(prog_row()), [])
        self.assertEqual(self.check(prog_row(state="стоит с 2026-11-30")), [])
        self.assertEqual(self.check(prog_row(state="ждёт владельца (макет)")), [])

    def test_row_without_state_is_red(self) -> None:
        self.assertTrue(any("не заполнена колонка «Состояние»" in p for p in self.check(prog_row(state=""))))

    def test_unknown_state_and_stand_without_date_are_red(self) -> None:
        self.assertTrue(self.check(prog_row(state="почти готово")))
        self.assertTrue(self.check(prog_row(state="стоит")))

    def test_missing_decision_date_is_red(self) -> None:
        self.assertTrue(any("нет в docs/DECISIONS.md" in p for p in self.check(prog_row(name="Программа (2026-01-01)"))))
        self.assertTrue(any("нет даты решения" in p for p in self.check(prog_row(name="Программа"))))

    def test_short_row_is_red(self) -> None:
        self.assertTrue(self.check("| 1 | TST | x |\n"))

    def test_counter_number_must_match_baseline(self) -> None:
        c = C.Counter("tst", "TST", "как", "что", lambda: (5, None), "штук")
        base = {"counters": {"tst": {"value": 5}}}
        with mock.patch.object(C, "COUNTERS", (c,)):
            self.assertEqual(pg.check_table(HEADER + prog_row(counter="штук — 5"), DECISIONS, base), [])
            bad = pg.check_table(HEADER + prog_row(counter="штук — 7"), DECISIONS, base)
            self.assertTrue(any("обнови PROGRAMS.md" in p for p in bad))
            self.assertTrue(any("обнови PROGRAMS.md" in p for p in pg.check_table(HEADER + prog_row(counter="заводится"), DECISIONS, base)))

    def test_later_names_program_without_decision_is_red(self) -> None:
        programs = HEADER + prog_row(code="DATA-MODEL", name="Единая модель данных (2026-12-02)")
        later = "| Что | Откуда | Условие |\n|---|---|---|\n"
        self.assertEqual(pg.check_later(later + "| Чистка меток | x | после этапа |\n", programs), [])
        self.assertTrue(pg.check_later(later + "| Единая модель данных, поля | x | после этапа |\n", programs))
        self.assertTrue(pg.check_later(later + "| DATA-MODEL | x | DECISIONS 2026-12-02: отложено |\n", programs))
        self.assertEqual(pg.check_later(later + "| DATA-MODEL | x | DECISIONS 2026-12-02: вернуть 2026-12-20 |\n", programs), [])

    def test_real_later_has_no_hidden_programs(self) -> None:
        root = C.ROOT
        later = (root / "docs/LATER.md").read_text(encoding="utf-8")
        programs = (root / "docs/PROGRAMS.md").read_text(encoding="utf-8")
        self.assertEqual(pg.check_later(later, programs), [])
        self.assertTrue(re.search(r"Как устроены счётчики", programs))


if __name__ == "__main__":
    unittest.main()
