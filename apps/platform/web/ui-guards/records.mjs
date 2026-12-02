// ЕД-6 guard, Platform side («запись выбирают, а не вписывают», ui-standard §8): a screen must not ask the employee to
// type a person, an address, a letter number, a unit or a currency that already exists as a record. The central fields are
// `shared/ui/pickers/CompanyPicker`, `PersonPicker` and `shared/ui/EmployeePicker`. The same rule for the contract lives in
// `packages/contracts/scripts/records_not_text.py` (request bodies); this file keeps the list of Platform field names.
//
// Two checks:
// 1. LISTS: the hooks that list or search companies, people of a counterparty and employees may be imported only by the
//    central fields (`shared/ui/pickers/*`, `shared/ui/EmployeePicker*`) and the pages of those entities themselves. A screen that
//    builds its own list for its own `<Select>` is a violation (it is how every screen got its own person field).
// 2. NAMES: in a module file that has a text input (`Input`, `Input.TextArea`, `AutoComplete`, `<input>`), every use of a
// field name from PATTERNS (a Form.Item `name`, an object key of the request, a prop, an i18n key like `t("brand.signatoryName")`)
// is a violation. Legitimate free text is marked IN THE FILE, not in an allow-list (a copy of a picked record: `x-record-snapshot-of`):
//     // x-free-text: signatory_position — a letter may be signed by an acting head («и. о.»)
// A violation that exists today is listed in `records-allowlist.json` (path + field + reason); the list only shrinks.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import ts from "typescript";

import { WEB_ROOT, webPath } from "./detect.mjs";

/** Code a screen is built from. Unlike the raw-UI guard it includes `shared/ui` (OnBehalf lives there); the central pickers themselves are skipped. */
export const RECORD_DIRS = ["src/modules", "src/features", "src/entities", "src/shared/ui"];

/**
 * Hooks of lists and searches whose result a screen would put into its own `<Select>`: companies (counterparties),
 * people of a counterparty, employees (staff). Take the record with the central field instead.
 */
export const LIST_HOOKS = {
  useSearchCounterparties:
    "pick the company with CompanyPicker (shared/ui/pickers), do not build your own list",
  useListCounterpartyPickerPeople:
    "pick the person with PersonPicker (shared/ui/pickers), do not build your own list",
  useListCounterpartyPeople:
    "pick the person with PersonPicker (shared/ui/pickers), do not build your own list",
  useListEmployees: "pick the employee with EmployeePicker (shared/ui), do not build your own list",
  useListEdsStaff: "pick the employee with EmployeePicker (shared/ui), do not build your own list",
  useListCrmClients:
    "pick the company with CompanyPicker (shared/ui/pickers), do not build your own list",
  useListCatalogSuppliers:
    "pick the company with CompanyPicker (shared/ui/pickers), do not build your own list",
  useListStockSuppliers:
    "pick the company with CompanyPicker (shared/ui/pickers), do not build your own list",
  useSearchEdsAddressees:
    "pick the addressee with PersonPicker (shared/ui/pickers), do not build your own list",
  useListStaffDirectory:
    "pick the employee with EmployeePicker (shared/ui), do not build your own list",
  useListEdsSigners:
    "pick the signatory with EmployeePicker (shared/ui), do not build your own list",
  useListCrmLeadManagers:
    "pick the employee with EmployeePicker (shared/ui), do not build your own list",
  useListCrmLeadColleagues:
    "pick the employee with EmployeePicker (shared/ui), do not build your own list",
  useListDeputyCandidates:
    "pick the employee with EmployeePicker (shared/ui), do not build your own list",
  useListEdsAddresseePeople:
    "pick the person with PersonPicker (shared/ui/pickers), do not build your own list",
};
/** Pages of the entities themselves (the employee directory, the people of counterparties): they own the list, not pick from it. */
export const ENTITY_PAGES = new Set([
  "src/modules/admin/org/OrgPage.tsx",
  "src/modules/chats/people/PeoplePage.tsx",
  "src/modules/crm/clients/ClientsPage.tsx",
]);
const PICKER_FILES = /(^|\/)(pickers\/|EmployeePicker|CompanyPicker|PersonPicker)/;

/**
 * THE list of patterns (one place). `field` is matched against snake_case names (camelCase and i18n key tails are
 * normalised: `signatoryName` → `signatory_name`). `exact`: a short common word, matched only as a whole name.
 * `use` is the sentence a developer reads: what to put on the screen instead of the text field.
 */
export const PATTERNS = [
  // the person who signs a document: comes from the employee directory, the letterhead takes it from the same record
  {
    field: "signatory_name",
    use: "pick the signatory with EmployeePicker (shared/ui) and send its id",
  },
  {
    field: "signatory_position",
    use: "take the position from the picked employee; an acting-head override is free text, mark it x-free-text",
  },
  // a name or position of a person who signs, manages, answers or receives: a record of an employee or a contact
  {
    field: "person_name_or_position",
    re: /^(person|contact|signatory|signer|director|manager|responsible|recipient)_(name|position)$/,
    use: "pick the person (EmployeePicker or PersonPicker) and send its id; name and position come from the record",
  },
  {
    field: "recipient_attention",
    use: "pick the addressee with PersonPicker and send its id; the «To» line is built from the record",
  },
  // the person on the other side (client, supplier, partner): a contact record of the company
  {
    field: "contact_person",
    use: "pick the contact with PersonPicker (shared/ui/pickers) and send its id",
  },
  {
    field: "counterparty_person",
    use: "pick the person of the counterparty with PersonPicker and send its id",
  },
  {
    field: "confirm_person",
    use: "pick the person who confirmed with PersonPicker and send its id",
  },
  {
    field: "source_person",
    use: "pick the person the information came from with PersonPicker and send its id",
  },
  {
    field: "any_person",
    re: /^(?!(set|on|in|new|is|get|has|use|with)_)[a-z0-9]+(_[a-z0-9]+)*_person$/,
    use: "pick the person with PersonPicker and send its id",
  },
  // `keys`: the label of the field is an i18n key, not the field name («От кого» of «Внести ответ партнёра» is sent as `person`)
  {
    field: "person",
    exact: true,
    keys: ["partnerSource.from"],
    use: "pick the person with PersonPicker and send its id",
  },
  // the addressee of a letter or an order: a contact (name) and one of its addresses, not a typed line
  { field: "to_name", use: "pick the addressee with PersonPicker and send its id" },
  {
    field: "to_email",
    use: "pick the contact and one of its e-mail addresses; do not type the address",
  },
  // the number of a letter we sent: choose the letter from the register
  {
    field: "outgoing_number",
    use: "pick the sent letter from the register, do not type its number",
  },
  // a unit of measure and a currency: closed lists of the company
  { field: "unit", exact: true, use: "pick the unit from the unit list (Select), do not type it" },
  {
    field: "currency",
    exact: true,
    use: "pick the currency from the currency list (Select), do not type its code",
  },
];

const TEXT_INPUTS = new Set([
  "Input",
  "Input.TextArea",
  "TextArea",
  "Input.Search",
  "AutoComplete",
  "input",
  "textarea",
]);

/** `signatoryName` → `signatory_name`, `signatory-name` → `signatory_name`. */
export const snake = (name) =>
  name
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/[-\s]+/g, "_")
    .toLowerCase();

/** The pattern for a name, with `field` = the name itself (a regex pattern covers many names). */
function matchField(name, { allowGeneric }) {
  const normalized = snake(name);
  const found = PATTERNS.find(
    (p) => (p.re ? p.re.test(normalized) : p.field === normalized) && (!p.exact || allowGeneric),
  );
  return found && { ...found, field: normalized };
}

/** Fields marked in the file: `x-free-text: <field>` (legitimate typed text) or `x-record-snapshot-of: <field>` (a copy filled from a picked record). */
function freeTextMarks(source) {
  const marks = new Set();
  for (const m of source.matchAll(/x-(?:free-text|record-snapshot-of):\s*([A-Za-z_]+)/g))
    marks.add(snake(m[1]));
  return marks;
}

/**
 * Violations in one file: `{ field, use, line, column }`, one per field (first use).
 * Names count as a use when they are: a JSX attribute name or its `name="…"` value, an object / type / destructuring key,
 * or the last segment of an i18n key passed to `t(...)`. Short common words (`person`, `unit`, `currency`) count only as
 * a Form.Item `name="…"`, a `string` prop, or an object key whose value is trimmed typed text.
 */
export function detectRecords(source, fileName = "file.tsx") {
  const file = ts.createSourceFile(
    fileName,
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  );
  let hasInput = false;
  const uses = [];
  const imports = [];
  const onEntityPage = ENTITY_PAGES.has(webPath(fileName));
  /** Is there a text input inside (or is it itself) this element? A Form.Item around a Select / picker is not a typed field. */
  const holdsTextInput = (element) => {
    let found = false;
    const look = (n) => {
      if (
        (ts.isJsxOpeningElement(n) || ts.isJsxSelfClosingElement(n)) &&
        TEXT_INPUTS.has(n.tagName.getText(file))
      )
        found = true;
      if (!found) ts.forEachChild(n, look);
    };
    look(element);
    return found;
  };
  const use = (node, name, generic) => {
    const pattern = matchField(name, { allowGeneric: generic });
    if (pattern === undefined) return;
    const { line, character } = file.getLineAndCharacterOfPosition(node.getStart(file));
    uses.push({ field: pattern.field, use: pattern.use, line: line + 1, column: character });
  };
  const visit = (node) => {
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      if (TEXT_INPUTS.has(node.tagName.getText(file))) {
        hasInput = true;
        // a text input bound to a variable named like a record: `<Input value={person} />`, `<Input id={ids.person} />`
        for (const attr of node.attributes.properties) {
          if (!ts.isJsxAttribute(attr) || !ts.isIdentifier(attr.name)) continue;
          if (!["value", "defaultValue", "id"].includes(attr.name.text)) continue;
          const expr =
            attr.initializer !== undefined && ts.isJsxExpression(attr.initializer)
              ? attr.initializer.expression
              : undefined;
          if (expr !== undefined && ts.isIdentifier(expr)) use(attr, expr.text, true);
          else if (expr !== undefined && ts.isPropertyAccessExpression(expr))
            use(attr, expr.name.text, true);
        }
      }
    }
    if (ts.isImportDeclaration(node) && !onEntityPage) {
      const named = node.importClause?.namedBindings;
      if (named !== undefined && ts.isNamedImports(named)) {
        for (const el of named.elements) {
          const hook = (el.propertyName ?? el.name).text;
          if (!Object.hasOwn(LIST_HOOKS, hook)) continue;
          const { line, character } = file.getLineAndCharacterOfPosition(el.getStart(file));
          imports.push({ field: hook, use: LIST_HOOKS[hook], line: line + 1, column: character });
        }
      }
    }
    if (ts.isJsxAttribute(node) && ts.isIdentifier(node.name)) {
      const isName = node.name.text === "name";
      if (isName && node.initializer !== undefined && ts.isStringLiteral(node.initializer)) {
        // `name="currency"` is a typed field only when a text input stands behind it: on a Select / picker it is a choice
        const element = node.parent.parent;
        const tag = element.tagName.getText(file);
        const typed =
          TEXT_INPUTS.has(tag) ||
          (/(^|\.)(Item|FormItem|Field)$/.test(tag) && holdsTextInput(element.parent));
        if (typed) use(node, node.initializer.text, true);
      } else if (!isName) {
        use(node, node.name.text, false);
      }
    }
    if (
      (ts.isPropertyAssignment(node) ||
        ts.isPropertySignature(node) ||
        ts.isBindingElement(node)) &&
      node.name !== undefined &&
      (ts.isIdentifier(node.name) || ts.isStringLiteral(node.name))
    ) {
      // a short common word is a request field only when it holds typed text: `person: value.trim()`; a `currency: string`
      // in a type, `money(x, { currency })` and `person: { id, name }` are display or form state, not input
      // (a typed field is found through its `<Form.Item name>` with a text input behind it)
      const typedText =
        ts.isPropertyAssignment(node) &&
        /\.(trim|toUpperCase)\(/.test(node.initializer.getText(file));
      use(node, node.name.text, typedText);
    }
    if (ts.isShorthandPropertyAssignment(node)) use(node, node.name.text, false);
    // a field name written as a string: `fieldsOf(failure).includes("outgoing_number")`
    if (ts.isStringLiteral(node) && !ts.isJsxAttribute(node.parent)) use(node, node.text, false);
    // t("brand.signatoryName") → last segment of the key
    if (
      ts.isCallExpression(node) &&
      ts.isIdentifier(node.expression) &&
      node.expression.text === "t" &&
      node.arguments[0] !== undefined &&
      ts.isStringLiteralLike(node.arguments[0])
    ) {
      const key = node.arguments[0].text;
      use(node, key.split(".").pop() ?? "", false);
      const byKey = PATTERNS.find((p) => p.keys?.includes(key));
      if (byKey !== undefined) use(node, byKey.field, true);
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  if (!hasInput) return imports;
  const marked = freeTextMarks(source);
  const seen = new Set();
  const typed = uses.filter((u) => {
    if (marked.has(u.field) || seen.has(u.field)) return false;
    seen.add(u.field);
    return true;
  });
  return [...imports, ...typed];
}

/** Is it a source the guard reads (screen code, not a test, not a central picker)? Path is web-relative POSIX. */
export function isRecordsGuarded(path) {
  return (
    RECORD_DIRS.some((dir) => path.startsWith(`${dir}/`)) &&
    /\.tsx?$/.test(path) &&
    !/\.test\.tsx?$/.test(path) &&
    !PICKER_FILES.test(path.replace(/^src\/shared\/ui\//, ""))
  );
}

function walk(dir, out) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walk(full, out);
    else out.push(full);
  }
  return out;
}

/** Every violation in the tree: `Map<"path|field", count>`. */
export function scanRecords() {
  const result = new Map();
  for (const dir of RECORD_DIRS) {
    for (const full of walk(join(WEB_ROOT, dir), [])) {
      const path = webPath(full);
      if (!isRecordsGuarded(path)) continue;
      for (const hit of detectRecords(readFileSync(full, "utf8"), full)) {
        result.set(`${path}|${hit.field}`, 1);
      }
    }
  }
  return result;
}

export function loadRecordsAllowlist() {
  return JSON.parse(readFileSync(join(WEB_ROOT, "ui-guards/records-allowlist.json"), "utf8"));
}
