import tseslint from "typescript-eslint";
import { RuleTester } from "eslint";
import { join } from "node:path";
import { afterAll, describe, expect, it } from "vitest";

import { WEB_ROOT } from "../../ui-guards/detect.mjs";
import plugin from "../../ui-guards/eslint-plugin.mjs";
import {
  LIST_HOOKS,
  PATTERNS,
  detectRecords,
  isRecordsGuarded,
  loadRecordsAllowlist,
  scanRecords,
} from "../../ui-guards/records.mjs";

Object.assign(RuleTester, { afterAll, describe, it });

/** Backlog of ЕД-6 on the Platform side: typed-text fields that exist today. It only goes down (lower it with the fix). */
const BASELINE = 39;

const fields = (source: string) => detectRecords(source).map((hit) => hit.field);

describe("records-not-text: detector (ЕД-6)", () => {
  it("finds the typed record fields the review named", () => {
    expect(fields(`const a = <Form.Item name="signatory_name"><Input /></Form.Item>;`)).toEqual([
      "signatory_name",
    ]);
    expect(fields(`const a = <Form.Item name="contact_person"><Input /></Form.Item>;`)).toEqual([
      "contact_person",
    ]);
    expect(fields(`const b = { to_name: to.trim() }; const c = <Input />;`)).toEqual(["to_name"]);
    expect(
      fields(`const f = fieldsOf(e).includes("outgoing_number"); const c = <Input />;`),
    ).toEqual(["outgoing_number"]);
    expect(fields(`const a = <Form.Item name="unit"><Input /></Form.Item>;`)).toEqual(["unit"]);
    expect(fields(`const r = { person: a.person.trim() }; const c = <Input />;`)).toEqual([
      "person",
    ]);
    expect(fields(`const l = t("brand.signatoryName"); const c = <Input />;`)).toEqual([
      "signatory_name",
    ]);
    expect(fields(`const l = t("partnerSource.from"); const c = <Input />;`)).toEqual(["person"]);
  });

  it("does not touch display: money formatting, object props, files without a text input", () => {
    expect(fields(`money(x, { currency: row.currency }); const c = <Input />;`)).toEqual([]);
    expect(fields(`const p = { person: { id, name } }; const c = <Input />;`)).toEqual([]);
    expect(fields(`const a = { to_name: to.trim() };`)).toEqual([]);
    // a choice is not a typed field, even when the file has a text input elsewhere
    expect(fields(`const c = <Select name="person" />; const d = <Input />;`)).toEqual([]);
    expect(
      fields(
        `const a = <Form.Item name="currency"><Select /></Form.Item>; const b = <Form.Item name="note"><Input /></Form.Item>;`,
      ),
    ).toEqual([]);
    expect(
      fields(
        `const a = <Form.Item name="currency"><SearchSelect /></Form.Item>; const b = <Input />;\ninterface V { currency: string }`,
      ),
    ).toEqual([]);
  });

  it("finds the wider set of people fields: name or position of a signer, manager, recipient, any *_person", () => {
    for (const name of [
      "director_name",
      "signer_name",
      "signer_position",
      "manager_name",
      "responsible_person",
      "responsible_name",
      "recipient_name",
      "contact_position",
      "recipient_attention",
      "customer_person",
    ]) {
      expect(fields(`const a = <Form.Item name="${name}"><Input /></Form.Item>;`), name).toEqual([
        name,
      ]);
    }
    expect(fields(`const a = <Input value={person} />;`)).toEqual(["person"]);
    expect(
      fields(`const f = (setPerson) => 1; const c = <Input onChange={set_person} />;`),
    ).toEqual([]);
  });

  it("own list of companies, people or employees is a violation: the hooks are for the central fields", () => {
    const own = `import { useListEmployees as list } from "../../shared/api/generated/platform-bff";
      const a = <Select options={list().data} />;`;
    // no text input in the file, still a violation: it is a list built here
    expect(detectRecords(own, "src/modules/x/Own.tsx").map((h) => h.field)).toEqual([
      "useListEmployees",
    ]);
    for (const hook of [
      "useListCrmClients",
      "useListStaffDirectory",
      "useListCatalogSuppliers",
      "useListStockSuppliers",
      "useListEdsSigners",
      "useListCrmLeadManagers",
      "useListCrmLeadColleagues",
      "useListDeputyCandidates",
    ])
      expect(Object.keys(LIST_HOOKS)).toContain(hook);
    for (const hook of Object.keys(LIST_HOOKS)) {
      expect(
        detectRecords(`import { ${hook} } from "g";`, "src/modules/x/A.tsx").map((h) => h.field),
      ).toEqual([hook]);
    }
    // the pages of the entities themselves and an unrelated hook
    expect(
      detectRecords(
        `import { useListEmployees } from "g";`,
        join(WEB_ROOT, "src/modules/admin/org/OrgPage.tsx"),
      ),
    ).toEqual([]);
    expect(detectRecords(`import { useListAudit } from "g";`, "src/modules/x/A.tsx")).toEqual([]);
    // x-free-text does not switch an own list off
    expect(
      detectRecords(
        `// x-free-text: useListEmployees — no\nimport { useListEmployees } from "g"; const c = <Input />;`,
        "src/modules/x/A.tsx",
      ).map((h) => h.field),
    ).toEqual(["useListEmployees"]);
  });

  it("x-free-text and x-record-snapshot-of in the file switch the field off", () => {
    const src = `// x-free-text: signatory_position — acting head («и. о.»)
      const a = <Form.Item name="signatory_position"><Input /></Form.Item>;
      const b = <Form.Item name="signatory_name"><Input /></Form.Item>;`;
    expect(fields(src)).toEqual(["signatory_name"]);
    expect(fields(`// x-record-snapshot-of: signatory_name — copied\n${src}`)).toEqual([]);
  });

  it("every pattern has a sentence for the developer", () => {
    for (const pattern of PATTERNS) expect(pattern.use.length).toBeGreaterThan(20);
  });

  it("the central pickers and tests are not read", () => {
    expect(isRecordsGuarded("src/shared/ui/pickers/PersonPicker.tsx")).toBe(false);
    expect(isRecordsGuarded("src/shared/ui/EmployeePicker.tsx")).toBe(false);
    expect(isRecordsGuarded("src/modules/erp/stock/X.test.tsx")).toBe(false);
    expect(isRecordsGuarded("src/shared/ui/OnBehalf.tsx")).toBe(true);
    expect(isRecordsGuarded("src/shared/ui/pickers/useCompanySearch.ts")).toBe(false);
    expect(isRecordsGuarded("src/modules/erp/stock/useStock.ts")).toBe(true);
  });
});

describe("records-not-text: ESLint rule", () => {
  const tester = new RuleTester({
    languageOptions: {
      parser: tseslint.parser,
      ecmaVersion: 2022,
      sourceType: "module",
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
  });
  const rule = plugin.rules["records-not-text"];
  const filename = join(WEB_ROOT, "src/modules/erp/new/NewForm.tsx");
  tester.run("records-not-text", rule, {
    valid: [
      {
        code: `const a = <Form.Item name="currency"><Select /></Form.Item>; const b = <Input />;`,
        filename,
      },
      { code: `const a = <Select name="unit" />;`, filename },
      {
        code: `// x-free-text: unit — the client's own wording\nconst a = <Form.Item name="unit"><Input /></Form.Item>;`,
        filename,
      },
    ],
    invalid: [
      {
        code: `import { useListEmployees } from "g";\nconst a = useListEmployees();`,
        filename,
        errors: [{ messageId: "typed" }],
      },
      {
        code: `const a = <Form.Item name="contact_person"><Input /></Form.Item>;`,
        filename,
        errors: [{ messageId: "typed" }],
      },
    ],
  });
});

describe("records-not-text: allow-list only shrinks", () => {
  const allow = loadRecordsAllowlist();
  const found = scanRecords();
  const key = (e: { path: string; field: string }) => `${e.path}|${e.field}`;

  it("every violation is in the allow-list (new ones are forbidden)", () => {
    const listed = new Set(allow.map(key));
    expect(
      [...found.keys()].filter((k) => !listed.has(k)),
      "new typed record field — use PersonPicker / CompanyPicker / EmployeePicker or a Select, or mark real free text with x-free-text",
    ).toEqual([]);
  });

  it("every entry is still a violation and has a reason (fixed ones are removed)", () => {
    expect(
      allow.filter((e) => !found.has(key(e))).map(key),
      "fixed — remove from ui-guards/records-allowlist.json and lower BASELINE",
    ).toEqual([]);
    expect(allow.filter((e) => e.reason.trim().length < 20).map(key)).toEqual([]);
  });

  it("the list equals the stored number: only down, never up", () => {
    expect(allow.length).toBe(BASELINE);
  });
});
