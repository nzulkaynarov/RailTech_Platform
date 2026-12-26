"""Счётчики-«храповики» программ и сторож реестра программ (scripts/ratchets/, docs/PROGRAMS.md).

Рост каждого вида счётчика краснит, уменьшение зелёное с подсказкой, повышение базы без причины краснит,
строка программы без состояния краснит. Дерево подменяется в памяти (tracked/read), файлов тест не пишет.
"""

import contextlib
import os
import types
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
            self.assertRegex(red[0], r"вырос с \d+ до \d+( \(новые места: .+\))?: .+|новые места .+")
            self.assertNotIn("--update", red[0])  # подсказка про базу — только при уменьшении

    def test_real_tree_matches_baseline(self) -> None:
        # В CI (задание со scripts/tests) BASE_REF — ветка PR; локально — origin/main, если она есть: так «повышение базы
        # без причины», удаление и ослабление счётчика краснят именно прогон unittest discover.
        env = os.environ.get("BASE_REF")
        ref = f"origin/{env}" if env else "origin/main"
        red, _ = check.run(base_ref=ref)
        self.assertEqual(red, [], msg="\n".join(red))

    # RESPONSIBLE
    def test_deal_team_broadcasts(self) -> None:
        planted = (
            "ids = CompanyMember.objects.filter(\n    company_id=own_company_id(), can_sell=True\n)",
            "ids = own.members.filter(is_active=True)",
            "ids = seller_team_user_ids(deal)",
        )
        for code in planted:
            with self.subTest(code=code):
                self.assertRed(grow("deal-team-broadcasts", {"apps/erp/backend/crm/services/new_mail.py": code}))
        buyers = {"apps/erp/backend/crm/services/new_mail.py": "ids = deal.company.members.filter(is_active=True)"}
        self.assertEqual(grow("deal-team-broadcasts", buyers), [])

    # DATA-MODEL
    def test_free_text_mark(self) -> None:
        p = "packages/contracts/openapi/zz_probe.yaml"
        self.assertRed(grow("free-text-marks", {p: "a:\n  x-free-text: потому что\n"}))

    def test_allowlists(self) -> None:
        for name, path in (("allowlist-contracts", "packages/contracts/records-not-text-allowlist.json"),
                           ("allowlist-screens", "apps/platform/web/ui-guards/records-allowlist.json")):
            more = json.dumps(json.loads(REAL_READ(path)) + [{"x": 1}])
            self.assertRed(grow(name, read={path: more}))

    def test_as_is_tables(self) -> None:
        path = "packages/contracts/data-model/as-is/summary.json"
        data = json.loads(REAL_READ(path))
        data["total"]["tables"] += 1
        self.assertRed(grow("tables-as-is", read={path: json.dumps(data)}))

    # WAY-OUT: код отказа без русского текста
    def test_refusal_code_without_text_is_red_and_with_text_is_green(self) -> None:
        code_file = "apps/erp/backend/zz_probe/refusals.py"
        words = "apps/platform/web/src/shared/i18n/ru/zz_probe.json"
        raise_it = 'raise CalcError("ZZ_PROBE_NO_TEXT", 403)\n'
        self.assertRed(grow("refusal-codes-without-text", {code_file: raise_it}))
        # ключ с кодом в русском словаре — отказ назван словами, счётчик не растёт
        spoken = json.dumps({"errors": {"zz_probe_no_text": "Нельзя: нужен директор."}}, ensure_ascii=False)
        self.assertEqual(grow("refusal-codes-without-text", {code_file: raise_it, words: spoken}), [])

    # WAY-OUT: своя копия разбора отказа вне общего переводчика — каждая форма краснит
    def test_refusal_exclusion_hides_a_code_and_cannot_rot(self) -> None:
        listed = C.ROOT.joinpath(C._REFUSAL_EXCLUSIONS).read_text(encoding="utf-8")
        entry = "erp:TOO_MANY_LOGIN_ATTEMPTS | apps/erp/backend/accounts/services/login_guard.py | no screen"
        source = "apps/erp/backend/accounts/services/login_guard.py"
        self.assertIn("erp:TOO_MANY_LOGIN_ATTEMPTS |", listed)
        counter = next(c for c in C.COUNTERS if c.name == "refusal-codes-without-text")

        def count(exclusions: str, code_text: str | None = None) -> tuple[int, dict[str, int] | None]:
            read = {C._REFUSAL_EXCLUSIONS: exclusions}
            if code_text is not None:
                read[source] = code_text
            with mock.patch.object(C, "read", lambda p: read[p] if p in read else REAL_READ(p)):
                return counter.compute()

        self.assertNotIn("erp:TOO_MANY_LOGIN_ATTEMPTS", count(entry)[1] or {})
        self.assertIn("erp:TOO_MANY_LOGIN_ATTEMPTS", count("")[1] or {})
        broken = {
            "no longer raises it": (entry, "pass\n"),
            "bad line": ("erp:TOO_MANY_LOGIN_ATTEMPTS | apps/erp/backend/accounts/services/login_guard.py", None),
            "not sorted": (entry + "\ncrm:no_code | apps/crm/backend/app/services/document_link_telegram.py | log", None),
            "duplicate": (entry + "\n" + entry, None),
            "is not a source file": ("erp:GONE_CODE | apps/erp/backend/gone.py | no screen", None),
            # one place only: a code that has a text in the dictionary cannot be excluded as well
            "has a text and an exclusion": (
                "erp:SERVICE_TEMPORARILY_UNAVAILABLE | apps/erp/backend/integration/mcp/gate.py | machine",
                None,
            ),
        }
        for message, (exclusions, code_text) in broken.items():
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                count(exclusions, code_text)

    def test_refusal_exclusion_covers_only_the_files_it_names(self) -> None:
        listed = "apps/erp/backend/accounts/views/company_team.py"
        other = "apps/erp/backend/catalog/desk/items.py"
        entry = f"erp:MEMBER_NOT_FOUND | {listed} | no screen"
        counter = next(c for c in C.COUNTERS if c.name == "refusal-codes-without-text")

        def count(exclusions: str, probe: str) -> None:
            read = {C._REFUSAL_EXCLUSIONS: exclusions, other: REAL_READ(other) + probe}
            with mock.patch.object(C, "read", lambda p: read[p] if p in read else REAL_READ(p)):
                counter.compute()

        count(entry, "")
        raised = 'raise ItemError("MEMBER_NOT_FOUND")\n'
        with self.assertRaisesRegex(ValueError, f"does not name, judge it: {other}"):
            count(entry, raised)
        count(f"erp:MEMBER_NOT_FOUND | {listed}, {other} | no screen", raised)
        with self.assertRaisesRegex(ValueError, f"{other} no longer raises it"):
            count(f"erp:MEMBER_NOT_FOUND | {listed}, {other} | no screen", "")

    def test_every_form_of_a_refusal_copy_is_red(self) -> None:
        web = "apps/platform/web/src/modules/zz_probe/Probe.tsx"
        bff = "apps/platform/bff/app/zz_probe.py"
        forms = {
            web: [
                'export const a = (e: ApiError) => { if (e.status === 403) return "forbidden"; };\n',
                'export const b = (e: ApiError) => (e.status === 403 ? "forbidden" : "other");\n',
                "export function c(e: ApiError) { switch (e.status) { case 403: return 1; } }\n",
                'export const d = (e: ApiError, t: T) => { if (e.status === 403) return t("x.forbidden"); };\n',
                "export const e = (s: number) => s == 403;\n",
                "export const f = (s: number) => 403 === s;\n",
                "export const g = (s: number, ok: boolean) => ok && s === 403;\n",
                "export const h = (s: number, ok: boolean) => ok || (s\n  === 403);\n",
                "export const i = (s: number, ok: boolean) => (ok && s !== 403);\n",
                'export const j = (m: string | undefined, t: T) => m ?? t("errors.FORBIDDEN");\n',
            ],
            bff: [
                'raise PlatformError("FORBIDDEN", "нет", status_code=403)\n',
                'raise PlatformError(code="FORBIDDEN", message="нет")\n',
                "STATUS = dict(status_code=403)\n",
                'raise HTTPException(403, "нет")\n',
                'raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)\n',
                "CODE = HTTPStatus.FORBIDDEN\n",
            ],
        }
        for path, bodies in forms.items():
            for body in bodies:
                self.assertRed(grow("refusal-copies", {path: body}))
        # общий слой shared/api — не копия
        shared = "apps/platform/web/src/shared/api/zz_probe.ts"
        self.assertEqual(grow("refusal-copies", {shared: "if (e.status === 403) return 1;\n"}), [])
        perm = "apps/platform/web/src/shared/lib/permissionSection.ts"
        self.assertEqual(grow("refusal-copies", {perm: "if (s === 403) return 1;\n"}), [])
        # один `PlatformError(..., status_code=403)` — одна копия, не две
        one = 'raise PlatformError(\n    "FORBIDDEN", "нет", status_code=403\n)\n'
        self.assertEqual(C._bff_copies(one), 1)

    # DATA-MODEL: расхождения модели (counts.deviations из deviations.yaml)
    DEVIATIONS = "packages/contracts/data-model/deviations.yaml"
    NEUTRAL = {"service_tables"}  # число служебных таблиц — не расхождение: растёт и убывает по делу (решение в PR)
    # ключ -> (счётчик, строка-якорь в файле, вставка перечня мест); без вставки счётчик — только число
    DM = {
        "split_store_entities": ("dm-split-store-entities", "D1_split_store:", "- entity: ZZ-99"),
        "text_instead_of_ref_db_columns": ("dm-text-instead-of-ref-db-columns", "    columns:", "    - erp.zz_probe.contact_name"),
        "text_instead_of_ref_contract_properties": ("dm-text-instead-of-ref-contract-properties", None, None),
        "dictionaries_in_several_places": ("dm-dictionaries-in-several-places", "D3_dictionaries_in_several_places:", "- dictionary: DIC-zz"),
        "dictionary_copies_in_code": ("dm-dictionary-copies-in-code", None, None),
        "erp_tables_without_provenance": ("dm-erp-tables-without-provenance", "  erp_not_yet_covered:", "  - erp.zz_probe"),
        "erp_business_tables_listed_as_service": ("dm-erp-business-tables-as-service", "  erp_business_tables_listed_as_service:", "  - erp.zz_probe"),
        "crm_eds_business_tables_without_provenance": ("dm-crm-eds-tables-without-provenance", "  crm_eds_business_tables_without_origin_kind:", "  - crm.zz_probe"),
        "service_tables_with_money_like_columns": ("dm-service-tables-with-money-columns", None, None),
        "entities_with_unresolved_source": ("dm-entities-unresolved-source", "D5_source_unresolved:", "- entity: ZZ-99"),
        "contract_money_property_forms": ("dm-contract-money-forms", None, None),
        "contract_error_response_schemas": ("dm-contract-error-schemas", None, None),
        "contract_enums_not_lower_case": ("dm-contract-enums-not-lower-case", None, None),
    }

    def bumped(self, key: str) -> str:
        """deviations.yaml с выросшим на 1 числом `key` и (если у счётчика есть перечень мест) новым местом в списке."""
        _, anchor, line = self.DM[key]
        out, done = [], False
        for ln in REAL_READ(self.DEVIATIONS).splitlines():
            m = re.match(rf"^(    {key}:\s*)(\d+)$", ln)
            out.append(f"{m.group(1)}{int(m.group(2)) + 1}" if m else ln)
            if anchor and not done and ln == anchor:
                out.append(line)
                done = True
        self.assertTrue(done or not anchor, msg=f"{key}: нет якоря {anchor!r}")
        return "\n".join(out) + "\n"

    def test_every_deviation_key_has_a_ratchet_or_is_neutral(self) -> None:
        # новый ключ counts.deviations без счётчика и без записи «нейтральное» — красный (мутация: убрать счётчик из COUNTERS)
        keys = set(re.findall(r"^    (\w+):\s*\d+\s*$", REAL_READ(self.DEVIATIONS).split("D1_split_store:")[0], re.M))
        self.assertEqual(keys, set(self.DM) | self.NEUTRAL)
        names = {c.name for c in C.COUNTERS}
        for key, (name, _, _) in self.DM.items():
            self.assertIn(name, names, msg=f"{key}: счётчика {name} нет в counters.py")

    def test_deviation_growth_turns_red_with_a_plain_text(self) -> None:
        for key, (name, _, _) in self.DM.items():
            red = grow(name, read={self.DEVIATIONS: self.bumped(key)}) if self.DM[key][1] is not None else None
            if red is None:  # у счётчика-числа список мест не нужен: растёт только число
                text = re.sub(rf"^(    {key}:\s*)(\d+)$", lambda m: f"{m.group(1)}{int(m.group(2)) + 1}", REAL_READ(self.DEVIATIONS), flags=re.M)
                red = grow(name, read={self.DEVIATIONS: text})
            self.assertRed(red)
            self.assertIn(f"{BASE['counters'][name]['value']} до {BASE['counters'][name]['value'] + 1}", red[0], msg=name)

    def test_new_place_is_red_even_if_the_number_is_the_same(self) -> None:
        # таблицу заменили другой: число то же, место новое — красный (счётчики с перечнем мест)
        name = "dm-erp-tables-without-provenance"
        items = dict(BASE["counters"][name]["items"])
        old = next(iter(items))
        moved = {("erp.zz_other" if k == old else k): v for k, v in items.items()}
        red, _ = check.compare({name: (BASE["counters"][name]["value"], moved)}, {"counters": {name: BASE["counters"][name]}})
        self.assertTrue(any("новые места" in r and "erp.zz_other" in r for r in red), msg=red)

    def test_deviation_decrease_is_accepted_by_update(self) -> None:
        key, name = "split_store_entities", "dm-split-store-entities"
        text = re.sub(rf"^(    {key}:\s*)(\d+)$", lambda m: f"{m.group(1)}{int(m.group(2)) - 1}", REAL_READ(self.DEVIATIONS), flags=re.M)
        text = text.replace("- entity: PTY-01\n", "- entity: PTY-01-gone\n", 1)  # число и перечень разошлись — подсчёт падает громко
        with mock.patch.object(C, "read", lambda p: text if p == self.DEVIATIONS else REAL_READ(p)):
            with self.assertRaisesRegex(ValueError, "перегенерируйте"):
                next(c for c in C.COUNTERS if c.name == name).compute()
        # честное уменьшение: убрали запись о сущности целиком
        lines = REAL_READ(self.DEVIATIONS).splitlines()
        i = lines.index("- entity: PTY-01")
        j = next(k for k in range(i + 1, len(lines)) if lines[k].startswith("- entity:"))
        honest = "\n".join(lines[:i] + lines[j:]) + "\n"
        honest = re.sub(rf"^(    {key}:\s*)(\d+)$", lambda m: f"{m.group(1)}{int(m.group(2)) - 1}", honest, flags=re.M)
        with mock.patch.object(C, "read", lambda p: honest if p == self.DEVIATIONS else REAL_READ(p)):
            value, items = next(c for c in C.COUNTERS if c.name == name).compute()
            base = {"counters": {name: copy.deepcopy(BASE["counters"][name])}}
            red, notes = check.compare({name: (value, items)}, base)
            self.assertEqual(red, [])
            self.assertTrue(any("уменьшился" in n and "--update" in n for n in notes))
            new, refused = check.update({name: (value, items)}, base)
        self.assertEqual(refused, [])
        self.assertEqual(new["counters"][name]["value"], BASE["counters"][name]["value"] - 1)
        self.assertNotIn("PTY-01", new["counters"][name]["items"])

    def test_text_record_columns_moved_into_the_model_counter(self) -> None:
        # прежние text-record-columns-{crm,erp,eds} = колонки модели (2 + 42 + 11 = 55) — один счётчик, снятые — через `removed`
        self.assertEqual(BASE["counters"]["dm-text-instead-of-ref-db-columns"]["value"], 55)
        for system in ("crm", "erp", "eds"):
            self.assertNotIn(f"text-record-columns-{system}", BASE["counters"])
            self.assertRegex(BASE["removed"][f"text-record-columns-{system}"], r"DECISIONS 2026-12-12: ")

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

    # признаки по всему коду: копия или переименование файла с тем же нарушением краснит
    def test_signature_counters_see_renamed_and_copied_files(self) -> None:
        probes = {
            "import-entries": "apps/erp/backend/sourcing/views_import_files.py",  # git mv views_imports.py -> views_import_files.py
            "ai-clients": "apps/crm/backend/app/integrations/litellm_v2.py",  # копия клиента пакета вне packages/rt-ai
            "pii-masks": "apps/crm/backend/app/security/pii_v2.py",
            "template-editors": "apps/platform/web/src/modules/admin/company/tabs/EmailTplEditor.tsx",
            "substitution-syntaxes": "apps/erp/backend/crm/services/placeholders_v2.py",
            "similar-blocks": "apps/platform/web/src/modules/crm/leads/LeadLookalike.tsx",
        }
        sources = {
            "import-entries": "apps/erp/backend/sourcing/views_imports.py",
            "ai-clients": "packages/rt-ai/rt_ai/client.py",
            "pii-masks": "packages/rt-ai/rt_ai/masking.py",
            "template-editors": "apps/platform/web/src/modules/admin/company/tabs/EmailTemplates.tsx",
            "substitution-syntaxes": "apps/erp/backend/crm/services/document_placeholders.py",
            "similar-blocks": "apps/platform/web/src/modules/crm/leads/LeadSimilar.tsx",
        }
        for name, new in probes.items():
            red = grow(name, {new: REAL_READ(sources[name])})
            self.assertTrue(red, msg=f"{name}: копия {sources[name]} как {new} не покраснила")
            self.assertTrue(any(new in r for r in red), msg=f"{name}: красная строка не называет {new}: {red}")

    def test_renamed_file_keeps_total_but_turns_red(self) -> None:
        moved = {"apps/erp/backend/sourcing/views_import_files.py": REAL_READ("apps/erp/backend/sourcing/views_imports.py")}
        gone = "apps/erp/backend/sourcing/views_imports.py"
        with mock.patch.object(C, "tracked", lambda: tuple(p for p in REAL_TRACKED if p != gone) + tuple(moved)), mock.patch.object(
            C, "read", lambda p: moved[p] if p in moved else REAL_READ(p)
        ):
            counter = next(c for c in C.COUNTERS if c.name == "import-entries")
            value, items = counter.compute()
            red, _ = check.compare({"import-entries": (value, items)}, {"counters": {"import-entries": BASE["counters"]["import-entries"]}})
        self.assertEqual(value, BASE["counters"]["import-entries"]["value"])
        self.assertTrue(any("views_import_files.py" in r for r in red), msg=red)

    def test_crm_mails_and_dictionary_files_are_counted(self) -> None:
        self.assertIn("apps/crm/backend/templates/email", " ".join(BASE["counters"]["mail-template-files"].get("items", {})) or "apps/crm/backend/templates/email")
        mails = [p for p in REAL_TRACKED if p.startswith("apps/crm/backend/templates/email/")]
        self.assertTrue(mails)
        self.assertEqual(C.by_path(r"^apps/crm/backend/templates/email/.*\.md$")[0], len(mails))
        self.assertIn("apps/platform/bff/app/dictionary_files.py", BASE["counters"]["import-entries"]["items"])
        self.assertIn("apps/crm/backend/app/services/mail_templates.py", BASE["counters"]["substitution-syntaxes"]["items"])

    def test_mail_template_files(self) -> None:
        self.assertRed(grow("mail-template-files", {"apps/erp/backend/templates/emails/zz_probe.txt": "x"}))

    def test_editing_a_counted_mail_or_base_template_is_not_growth(self) -> None:
        # правка текста уже учтённого письма — обычная работа: считается файл, а не его длина
        mail = next(iter(BASE["counters"]["mail-template-files"]["items"]))
        base_html = "apps/erp/backend/templates/emails/base.html"
        longer = {mail: REAL_READ(mail) + "\nещё строка\n", base_html: REAL_READ(base_html) + "\n<!-- x -->\n"}
        self.assertEqual(grow("mail-template-files", read=longer), [])
        self.assertEqual(grow("substitution-syntaxes", read=longer), [])

    def test_common_solutions_and_consumers_are_not_counted(self) -> None:
        web = "apps/platform/web/src/"
        # общий блок «Похоже на» в shared и экран, который его вызывает, — не нарушение
        self.assertEqual(grow("similar-blocks", {
            web + "shared/similar/SimilarBlock.tsx": "export function SimilarBlock() { return null; }\n",
            web + "modules/erp/zz_probe/Page.tsx": "const rows = useSimilarRecords(id);\nimport { x } from '../register/duplicates';\n",
        }), [])
        # свой блок в модуле — нарушение
        self.assertRed(grow("similar-blocks", {web + "modules/erp/zz_probe/DuplicateHint.tsx": "export function DuplicateHint() { return null; }\n"}))
        # выбор готового шаблона — потребитель, сохранение шаблона — редактор
        self.assertEqual(grow("template-editors", {
            web + "modules/crm/zz_probe/Composer.tsx": "const t = useListCrmReplyTemplates();\n<BodyEditor />\n"}), [])
        self.assertRed(grow("template-editors", {
            web + "modules/crm/zz_probe/Editor.tsx": "const save = useUpdateCrmReplyTemplate();\n"}))
        # служба шаблонов и промпты моделей — не «свой разбор подстановок»
        items = BASE["counters"]["substitution-syntaxes"]["items"]
        self.assertNotIn("apps/erp/backend/crm/services/template_word.py", items)
        self.assertFalse([p for p in items if p.endswith("/prompts.py")])
        own = 'import re\nRX = re.compile(r"\\{(\\w+)\\}")  # placeholder\n'
        self.assertEqual(grow("substitution-syntaxes", {"apps/erp/backend/ai/zz_probe/prompts.py": own}), [])
        self.assertRed(grow("substitution-syntaxes", {"apps/erp/backend/crm/zz_probe/render.py": own}))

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

    def test_geometry_violations(self) -> None:
        path = "apps/platform/web/e2e/geometry-baseline/zz_probe.json"
        body = '{"chromium › zz": ["/zz@1512 | overlap | button «Zz»"]}\n'
        self.assertRed(grow("ui-geometry-violations", {path: body}))
        # the items are the keys themselves: an old violation swapped for a new one turns red at the same total
        counter = next(c for c in C.COUNTERS if c.name == "ui-geometry-violations")
        value, items = counter.compute()
        self.assertEqual(value, len(items))
        self.assertTrue(all(key.count(" | ") == 2 for key in items))
        # the two spacing rules have a counter of their own and do not move the old one
        body = '{"chromium › zz": ["/zz@1512 | note-gap | input «Zz»"]}\n'
        self.assertRed(grow("ui-geometry-spacing", {path: body}))
        self.assertEqual(grow("ui-geometry-violations", {path: body}), [])
        # and so have the two rules of a field and what stands in it
        body = '{"chromium › zz": ["/zz@390 | field-center | icon in field «Zz»"]}\n'
        self.assertRed(grow("ui-geometry-field-center", {path: body}))
        self.assertEqual(grow("ui-geometry-violations", {path: body}), [])
        # a stretched control is counted apart too
        body = '{"chromium › zz": ["/zz@1512 | stretched-control | field «Zz»"]}\n'
        self.assertRed(grow("ui-geometry-stretched-control", {path: body}))
        self.assertEqual(grow("ui-geometry-violations", {path: body}), [])
        body = '{"chromium › zz": ["/zz@1512 | detached-field | field «Zz»"]}\n'
        self.assertRed(grow("ui-geometry-detached-field", {path: body}))
        self.assertEqual(grow("ui-geometry-violations", {path: body}), [])

    def test_shared_css_and_notify_layer_do_not_count(self) -> None:
        self.assertEqual(grow("css-lines-outside-shared", {"apps/platform/web/src/shared/zz/x.css": ".a {}\n" * 50}), [])
        self.assertEqual(grow("antd-message-imports", {"apps/platform/web/src/shared/notify/Zz.tsx": 'import { message } from "antd";\n'}), [])

    # PROCESSES
    def test_process_additions(self) -> None:
        p = "/".join(["docs/research", "2026-11-21-processes-as-data", "additions", "zz_probe" + ".md"])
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

    def test_removed_counter_is_red_without_reason(self) -> None:
        ref = {"counters": {"a": {"value": 5}, "b": {"value": 1}}}
        gone = {"counters": {"a": {"value": 5}}}
        self.assertTrue(any(r.startswith("b:") for r in check.removed_without_reason(gone, ref)))
        explained = {"counters": {"a": {"value": 5}}, "removed": {"b": "DECISIONS 2026-12-12: заменён моделью"}}
        self.assertEqual(check.removed_without_reason(explained, ref), [])
        self.assertTrue(check.validate_reasons({"counters": {}, "removed": {"b": "потому что"}}, check.decision_dates()))

    def test_baseline_in_repo_has_no_unexplained_raise_marks(self) -> None:
        self.assertEqual(check.validate_reasons(check.load_baseline(), check.decision_dates()), [])


class WeakeningIsRed(unittest.TestCase):
    """`ref_mod=C` — прежний способ подсчёта (как в базовой ветке); `current` — что даёт способ из PR."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.real = C.compute_all()
        value, items = cls.real["px-literals"]
        cls.weaker = {**cls.real, "px-literals": (value - 100, items)}  # PR исключил каталог из подсчёта

    def weakened(self, base: dict, ref_base: dict) -> list[str]:
        return check.weakened_counters(base, ref_base, "origin/main", ref_mod=C, current=self.weaker)

    def test_weakened_counting_is_red_even_when_the_baseline_is_untouched(self) -> None:
        # первый из двух PR: признак сужен, базу не трогали (её понизят следующим PR) — красный уже здесь
        red = self.weakened(copy.deepcopy(BASE), copy.deepcopy(BASE))
        self.assertTrue(any(r.startswith("px-literals") and "считает меньше" in r for r in red), msg=red)

    def test_weakened_counting_with_lowered_baseline_is_red(self) -> None:
        lowered = copy.deepcopy(BASE)
        lowered["counters"]["px-literals"]["value"] -= 100
        red = self.weakened(lowered, copy.deepcopy(BASE))
        self.assertTrue(any(r.startswith("px-literals") and "считает меньше" in r for r in red), msg=red)

    def test_fresh_reason_allows_the_new_counting(self) -> None:
        explained = copy.deepcopy(BASE)
        explained["counters"]["px-literals"]["redefined_because"] = "DECISIONS 2026-12-12: граница выборки"
        self.assertEqual(self.weakened(explained, copy.deepcopy(BASE)), [])

    def test_reason_already_in_the_base_branch_does_not_cover_a_new_weakening(self) -> None:
        old_reason = copy.deepcopy(BASE)
        old_reason["counters"]["px-literals"]["redefined_because"] = "DECISIONS 2026-12-12: граница выборки"
        red = self.weakened(copy.deepcopy(old_reason), old_reason)
        self.assertTrue(any(r.startswith("px-literals") and "считает меньше" in r for r in red), msg=red)

    def test_same_counting_is_quiet(self) -> None:
        self.assertEqual(
            check.weakened_counters(copy.deepcopy(BASE), copy.deepcopy(BASE), "origin/main", ref_mod=C, current=self.real), []
        )

    def test_growth_by_old_counting_is_red(self) -> None:
        ref_base = copy.deepcopy(BASE)
        ref_base["counters"]["px-literals"]["value"] -= 5  # по прежнему способу дерево PR выше базы базовой ветки
        red = check.weakened_counters(copy.deepcopy(BASE), ref_base, "origin/main", ref_mod=C, current=self.real)
        self.assertTrue(any(r.startswith("px-literals вырос") for r in red), msg=red)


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

    def test_manual_number_needs_mark_and_machine_number_needs_counter(self) -> None:
        self.assertEqual(self.check(prog_row(counter="параллельных механизмов — 9 (вручную, сверяется по пятницам)")), [])
        bad = self.check(prog_row(counter="параллельных механизмов — 9"))
        self.assertTrue(any("не считается машиной" in p for p in bad), msg=bad)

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

    def test_later_sees_program_by_synonym_from_the_name_column(self) -> None:
        programs = HEADER + prog_row(code="SIMILAR", name="Один блок «Похоже на» (2026-12-02)")
        later = "| Что | Откуда | Условие |\n|---|---|---|\n"
        red = pg.check_later(later + "| Поиск дублей, остаток: после срезов «Похоже на» | x | после этапа |\n", programs)
        self.assertTrue(any("«Похоже на»" in p for p in red), msg=red)
        self.assertEqual(pg.check_later(later + "| Поиск дублей | x | DECISIONS 2026-12-02: вернуть 2026-12-20 «Похоже на» |\n", programs), [])
        self.assertEqual(pg.check_later(later + "| Чистка меток | x | после этапа |\n", programs), [])

    def test_real_later_has_no_hidden_programs(self) -> None:
        root = C.ROOT
        later = (root / "docs/LATER.md").read_text(encoding="utf-8")
        programs = (root / "docs/PROGRAMS.md").read_text(encoding="utf-8")
        self.assertEqual(pg.check_later(later, programs), [])
        self.assertTrue(re.search(r"Как устроены счётчики", programs))


if __name__ == "__main__":
    unittest.main()
