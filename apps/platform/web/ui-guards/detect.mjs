// Detector of "raw" UI in module code (ЕВ-1а). One source of truth for the ESLint rule (`eslint-plugin.mjs`), the
// allow-list tests (`src/test/uiGuards.test.ts`) and the coverage number (`coverage.mjs`).
import { readFileSync, readdirSync } from "node:fs";
import { join, relative, sep } from "node:path";
import ts from "typescript";

export const WEB_ROOT = join(import.meta.dirname, "..");
/** Module code: everything a screen is built from. `shared/ui` and `app` are where the shared parts live. */
export const GUARDED_DIRS = ["src/modules", "src/features", "src/entities"];

/** Kinds of TS violations and the message the ESLint rule gives for each. */
export const KINDS = {
  drawer:
    "Raw AntD Drawer is forbidden in module code: use the shared panel (FormSheet / Sheet) — widths 480 or 640 only (ui-standard §6).",
  confirm:
    "Popconfirm / modal.confirm are forbidden in module code: one confirmation — useConfirmAction (shared/ui) (ui-standard §6).",
  table:
    "Raw AntD Table / <table> is forbidden in module code: RegistryTable (shared/ui) gives the card, header band, rows, selection, pager and states (ui-standard §7).",
  spin: "Spin is forbidden in module code: loading is a skeleton shaped like the content — ListSkeleton / Skeleton (ui-standard §7).",
  modal:
    "Raw AntD Modal is forbidden in module code: Dialog (448, 1–3 fields) or FormSheet (ui-standard §6).",
  "confirm-unmarked":
    'useConfirmAction without `irreversible: "<why it cannot be undone>"` is forbidden: a reversible action runs at once and offers «Undo»; a question is only for money, signature, sending out, deletion (ui-standard §15 п. 9).',
  "warn-tone":
    "A warning or red colour chosen in module code is forbidden: colour means deviation only and a status gets its tone from shared/lib/statuses.ts; information, a draft or the source of a record is a neutral label (ui-standard §17 п. 2, 6).",
  "block-button":
    "A `block` button is forbidden in module code: actions go in ActionRow (shared/ui/FormParts) — content width, one height, 8 px gap, full width only on a phone (ui-standard §4).",
};
/** CSS kind: table styling in a module stylesheet. */
export const CSS_KIND = "css-table";
export const CSS_MESSAGE =
  "Table styling in module CSS is forbidden: the look of a list is given by DataTable / RegistryTable (shared/ui).";
/** CSS kind: a module's own spacing of a row of buttons. */
export const ACTIONS_CSS_KIND = "css-button-row";
export const ACTIONS_CSS_MESSAGE =
  "Own button-row spacing in module CSS is forbidden: the row is ActionRow / ToggleRow (shared/ui/FormParts) (ui-standard §4).";
export const ALL_KINDS = [...Object.keys(KINDS), CSS_KIND, ACTIONS_CSS_KIND];

const IMPORT_KIND = {
  Drawer: "drawer",
  Popconfirm: "confirm",
  Table: "table",
  Spin: "spin",
  Modal: "modal",
};
/** Deep imports: `antd/es/drawer`, `antd/lib/table/Table`, `antd/drawer` — the folder names the component. */
const FOLDER_KIND = Object.fromEntries(
  Object.entries(IMPORT_KIND).map(([name, kind]) => [name.toLowerCase(), kind]),
);

/** Kind of an `antd` module specifier that is a deep import of a guarded component, else undefined. */
function deepImportKind(specifier) {
  const match = /^antd\/(?:es\/|lib\/)?([a-z-]+)(?:\/|$)/.exec(specifier);
  return match === null ? undefined : FOLDER_KIND[match[1]];
}

/** Components whose `tone` / `color` attribute is a colour of a label, and the colours that signal a deviation. */
const TONE_TAGS = new Set(["StatusTag", "Tag", "Badge", "DataTag"]);
const LOUD_TONES = new Set(["red", "gold", "orange", "volcano", "yellow", "warning", "error"]);
/** String literals an attribute can take: `"red"`, `{"red"}`, `{a ? "red" : "blue"}` (nested too). Other expressions give none. */
function literalValues(node) {
  if (node === undefined) return [];
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return [node.text];
  if (ts.isJsxExpression(node)) return literalValues(node.expression);
  if (
    ts.isParenthesizedExpression(node) ||
    ts.isAsExpression(node) ||
    ts.isSatisfiesExpression(node) ||
    ts.isNonNullExpression(node) ||
    ts.isTypeAssertionExpression(node)
  ) {
    return literalValues(node.expression);
  }
  if (
    ts.isBinaryExpression(node) &&
    [
      ts.SyntaxKind.QuestionQuestionToken,
      ts.SyntaxKind.BarBarToken,
      ts.SyntaxKind.AmpersandAmpersandToken,
    ].includes(node.operatorToken.kind)
  ) {
    return [...literalValues(node.left), ...literalValues(node.right)];
  }
  if (ts.isConditionalExpression(node)) {
    return [...literalValues(node.whenTrue), ...literalValues(node.whenFalse)];
  }
  return [];
}
/** Has the object literal a non-empty string property `irreversible`? */
function hasIrreversibleMark(arg) {
  if (arg === undefined || !ts.isObjectLiteralExpression(arg)) return false;
  return arg.properties.some(
    (prop) =>
      ts.isPropertyAssignment(prop) &&
      (ts.isIdentifier(prop.name) || ts.isStringLiteral(prop.name)) &&
      prop.name.text === "irreversible" &&
      (ts.isStringLiteral(prop.initializer) ||
        ts.isNoSubstitutionTemplateLiteral(prop.initializer)) &&
      prop.initializer.text.trim().length > 0,
  );
}
/** Local names of the hook: `useConfirmAction` itself and every `import { useConfirmAction as ask }` (filled per file). */
let hookNames = new Set(["useConfirmAction"]);
/** `useConfirmAction()`, `ask()` for an aliased import, `UI.useConfirmAction()` through a namespace import. */
const isUseConfirmAction = (node) =>
  ts.isCallExpression(node) &&
  ((ts.isIdentifier(node.expression) && hookNames.has(node.expression.text)) ||
    (ts.isPropertyAccessExpression(node.expression) &&
      node.expression.name.text === "useConfirmAction"));

const isUseApp = (node) =>
  ts.isCallExpression(node) &&
  ts.isIdentifier(node.expression.name ?? node.expression) &&
  (ts.isPropertyAccessExpression(node.expression)
    ? node.expression.name.text === "useApp"
    : node.expression.text === "useApp");
const isUseModal = (node) =>
  ts.isCallExpression(node) &&
  ts.isPropertyAccessExpression(node.expression) &&
  node.expression.name.text === "useModal";

/**
 * Violations in one TS/TSX source: `{ kind, line, column }` (1-based line, 0-based column, like ESLint).
 * Caught: Drawer / Popconfirm / Table / Spin / Modal imported from "antd" (named) or from `antd/es|lib/<x>`; the same
 * components reached through a namespace or default import (`import * as antd`, `<antd.Table/>`, `const { Drawer } = antd`);
 * `<table>`; `modal.confirm()` / `Modal.confirm()` and confirm on any alias of the `modal` that `App.useApp()` or
 * `Modal.useModal()` hands out (`const { modal: dialogs } = App.useApp()`, `app.modal.confirm()`).
 */
export function detectTs(source, fileName = "file.tsx") {
  const file = ts.createSourceFile(
    fileName,
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  );
  const found = [];
  const at = (node, kind) => {
    const { line, character } = file.getLineAndCharacterOfPosition(node.getStart(file));
    found.push({ kind, line: line + 1, column: character });
  };
  const namespaces = new Set(); // identifiers bound to the whole "antd" module
  const modalAliases = new Set(["modal", "Modal"]);
  const appAliases = new Set(); // `const app = App.useApp()`
  const confirmAliases = new Set(); // `const confirm = useConfirmAction()`, `const d = confirm`
  const toneTags = new Map(); // local tag name -> guarded name: `import { Tag as T } from "antd"`
  hookNames = new Set(["useConfirmAction"]);
  const buttonTags = new Set(["Button"]); // `import { Button as B } from "antd"`
  const bindTag = (local, imported) => {
    if (imported === "Button") buttonTags.add(local);
    if (TONE_TAGS.has(imported) || imported === "Alert") toneTags.set(local, imported);
  };
  // pass 1: aliases
  const collect = (node) => {
    if (
      ts.isImportDeclaration(node) &&
      node.importClause?.namedBindings !== undefined &&
      ts.isNamedImports(node.importClause.namedBindings)
    ) {
      for (const el of node.importClause.namedBindings.elements) {
        const imported = (el.propertyName ?? el.name).text;
        if (imported === "useConfirmAction") hookNames.add(el.name.text);
        bindTag(el.name.text, imported);
      }
    }
    if (
      ts.isImportDeclaration(node) &&
      ts.isStringLiteral(node.moduleSpecifier) &&
      node.moduleSpecifier.text === "antd" &&
      node.importClause !== undefined
    ) {
      const { name, namedBindings } = node.importClause;
      if (name !== undefined) namespaces.add(name.text);
      if (namedBindings !== undefined && ts.isNamespaceImport(namedBindings)) {
        namespaces.add(namedBindings.name.text);
      }
    }
    if (ts.isVariableDeclaration(node) && node.initializer !== undefined) {
      const init = node.initializer;
      if (ts.isObjectBindingPattern(node.name) && isUseApp(init)) {
        for (const el of node.name.elements) {
          const source = (el.propertyName ?? el.name).text;
          if (source === "modal" && ts.isIdentifier(el.name)) modalAliases.add(el.name.text);
        }
      } else if (ts.isArrayBindingPattern(node.name) && isUseModal(init)) {
        const first = node.name.elements[0];
        if (first !== undefined && ts.isBindingElement(first) && ts.isIdentifier(first.name)) {
          modalAliases.add(first.name.text);
        }
      } else if (ts.isIdentifier(node.name)) {
        if (isUseConfirmAction(init)) confirmAliases.add(node.name.text);
        if (ts.isIdentifier(init) && confirmAliases.has(init.text))
          confirmAliases.add(node.name.text);
        if (isUseApp(init)) appAliases.add(node.name.text);
        else if (
          ts.isPropertyAccessExpression(init) &&
          init.name.text === "modal" &&
          (isUseApp(init.expression) ||
            (ts.isIdentifier(init.expression) && appAliases.has(init.expression.text)))
        ) {
          modalAliases.add(node.name.text);
        }
      }
    }
    // `const { Tag: T } = antd`
    if (
      ts.isVariableDeclaration(node) &&
      ts.isObjectBindingPattern(node.name) &&
      node.initializer !== undefined &&
      ts.isIdentifier(node.initializer) &&
      namespaces.has(node.initializer.text)
    ) {
      for (const el of node.name.elements) {
        if (ts.isIdentifier(el.name)) bindTag(el.name.text, (el.propertyName ?? el.name).text);
      }
    }
    ts.forEachChild(node, collect);
  };
  collect(file);
  collect(file); // second sweep: an alias of an alias declared before its source in the text order
  const isModalRef = (expr) =>
    (ts.isIdentifier(expr) && modalAliases.has(expr.text)) ||
    (ts.isPropertyAccessExpression(expr) &&
      expr.name.text === "modal" &&
      (isUseApp(expr.expression) ||
        (ts.isIdentifier(expr.expression) && appAliases.has(expr.expression.text)))) ||
    (ts.isPropertyAccessExpression(expr) &&
      ts.isIdentifier(expr.expression) &&
      namespaces.has(expr.expression.text) &&
      expr.name.text === "Modal");
  // pass 2: violations
  const visit = (node) => {
    if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier)) {
      const specifier = node.moduleSpecifier.text;
      if (specifier === "antd") {
        const bindings = node.importClause?.namedBindings;
        if (bindings !== undefined && ts.isNamedImports(bindings)) {
          for (const element of bindings.elements) {
            const kind = IMPORT_KIND[(element.propertyName ?? element.name).text];
            if (kind !== undefined) at(element, kind);
          }
        }
      } else {
        const kind = deepImportKind(specifier);
        if (kind !== undefined) at(node, kind);
      }
    }
    // `<antd.Table/>`, `antd.Drawer`, `antd.Modal.confirm()`
    if (
      ts.isPropertyAccessExpression(node) &&
      ts.isIdentifier(node.expression) &&
      namespaces.has(node.expression.text)
    ) {
      const kind = IMPORT_KIND[node.name.text];
      if (kind !== undefined) at(node, kind);
    }
    // `const { Drawer } = antd`
    if (
      ts.isVariableDeclaration(node) &&
      ts.isObjectBindingPattern(node.name) &&
      node.initializer !== undefined &&
      ts.isIdentifier(node.initializer) &&
      namespaces.has(node.initializer.text)
    ) {
      for (const element of node.name.elements) {
        const kind = IMPORT_KIND[(element.propertyName ?? element.name).text];
        if (kind !== undefined) at(element, kind);
      }
    }
    if (
      (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) &&
      ts.isIdentifier(node.tagName) &&
      node.tagName.text === "table"
    ) {
      at(node, "table");
    }
    // `confirm({ action, object })` through `useConfirmAction()` — the object must say why it cannot be undone
    if (
      ts.isCallExpression(node) &&
      ((ts.isIdentifier(node.expression) && confirmAliases.has(node.expression.text)) ||
        isUseConfirmAction(node.expression)) &&
      !hasIrreversibleMark(node.arguments[0])
    ) {
      at(node, "confirm-unmarked");
    }
    // `<Button block>` (also `block={cond}`; `block={false}` is not a block button)
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      const name = node.tagName;
      const isButton = ts.isIdentifier(name)
        ? buttonTags.has(name.text)
        : ts.isPropertyAccessExpression(name) &&
          ts.isIdentifier(name.expression) &&
          namespaces.has(name.expression.text) &&
          name.name.text === "Button";
      if (isButton) {
        for (const attr of node.attributes.properties) {
          if (!ts.isJsxAttribute(attr) || attr.name.getText(file) !== "block") continue;
          const value = attr.initializer;
          const off =
            value !== undefined &&
            ts.isJsxExpression(value) &&
            value.expression?.kind === ts.SyntaxKind.FalseKeyword;
          if (!off) at(attr, "block-button");
        }
      }
    }
    // a loud colour of a label or an Alert chosen in the module
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      // `<Tag>`, `<T>` for an aliased import, `<antd.Tag>` / `<A.Tag>` through a namespace
      const tagName = node.tagName;
      const tag = ts.isIdentifier(tagName)
        ? (toneTags.get(tagName.text) ?? tagName.text)
        : ts.isPropertyAccessExpression(tagName) &&
            ts.isIdentifier(tagName.expression) &&
            namespaces.has(tagName.expression.text)
          ? tagName.name.text
          : "";
      const attrName =
        tag === "Alert" ? "type" : TONE_TAGS.has(tag) ? ["tone", "color"] : undefined;
      if (attrName !== undefined) {
        for (const attr of node.attributes.properties) {
          if (!ts.isJsxAttribute(attr) || !ts.isIdentifier(attr.name)) continue;
          const wanted = Array.isArray(attrName)
            ? attrName.includes(attr.name.text)
            : attr.name.text === attrName;
          if (!wanted) continue;
          const values = literalValues(attr.initializer);
          const loud =
            tag === "Alert" ? values.includes("warning") : values.some((v) => LOUD_TONES.has(v));
          if (loud) at(attr, "warn-tone");
        }
      }
    }
    if (
      ts.isCallExpression(node) &&
      ts.isPropertyAccessExpression(node.expression) &&
      node.expression.name.text === "confirm" &&
      isModalRef(node.expression.expression)
    ) {
      at(node, "confirm");
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
}

const TABLE_SELECTOR =
  /(^|[\s>+~(])(table|thead|tbody|tfoot|tr|th|td|caption)(?![\w-])|\.ant-table/;
/** Classes and state of the shared frame: a module must not restyle them (`.pf-x .pf-dt-table [data-selected]`). */
const FRAME_SELECTOR = /\.pf-(dt|fixed)-table(?![\w-])|\[data-selected\b/;

/** Table styling in one stylesheet: `{ kind: "css-table", line, column, selector }` per offending selector. */
export function detectCss(source) {
  const found = [];
  const blank = source.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "));
  const rule = /([^{}]+)\{/g;
  let match;
  while ((match = rule.exec(blank)) !== null) {
    const prelude = match[1];
    const start = match.index + (prelude.length - prelude.trimStart().length);
    const text = prelude.trim();
    if (text.startsWith("@")) continue;
    // attribute values and strings are not selectors of table elements
    const clean = text.replace(/\[[^\]]*\]/g, "[]").replace(/(["']).*?\1/g, "");
    if (
      clean.split(",").some((part) => TABLE_SELECTOR.test(part.trim())) ||
      FRAME_SELECTOR.test(text)
    ) {
      const line = blank.slice(0, start).split("\n").length;
      found.push({ kind: CSS_KIND, line, column: 0, selector: text.replace(/\s+/g, " ") });
    }
  }
  return found;
}

/** A class that names a row of buttons, and the declarations that lay such a row out. */
const ACTIONS_SELECTOR = /\.[\w-]*(?:actions|buttons|btns|secondary)(?![\w])/;
const ACTIONS_LAYOUT =
  /(?:^|[;\s])(?:(?:row-|column-)?gap|margin[\w-]*)\s*:|display\s*:\s*(?:inline-)?(?:flex|grid)/;
/** Stretching or spacing antd buttons themselves. */
const BUTTON_LAYOUT = /(?:^|[;\s])(?:width\s*:\s*100%|margin[\w-]*\s*:)/;

/** Own button-row spacing in one stylesheet: `{ kind: "css-button-row", line, column, selector }` per rule. */
export function detectActionsCss(source) {
  const found = [];
  const blank = source.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "));
  const rule = /([^{}]+)\{([^{}]*)\}/g;
  let match;
  while ((match = rule.exec(blank)) !== null) {
    const prelude = match[1];
    const start = match.index + (prelude.length - prelude.trimStart().length);
    const text = prelude.trim();
    const body = match[2];
    if (
      (ACTIONS_SELECTOR.test(text) && ACTIONS_LAYOUT.test(body)) ||
      (text.includes(".ant-btn") && BUTTON_LAYOUT.test(body))
    ) {
      const line = blank.slice(0, start).split("\n").length;
      const selector = text.replace(/\s+/g, " ");
      found.push({ kind: ACTIONS_CSS_KIND, line, column: 0, selector });
    }
  }
  return found;
}

/** Repo-relative POSIX path from the web root, e.g. `src/modules/admin/org/OrgPage.tsx`. */
export function webPath(absolute) {
  return relative(WEB_ROOT, absolute).split(sep).join("/");
}

function walk(dir, out) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walk(full, out);
    else out.push(full);
  }
  return out;
}

/** Is it a guarded source (module code, not a test)? Path is web-relative POSIX. */
export function isGuardedTs(path) {
  return (
    GUARDED_DIRS.some((dir) => path.startsWith(`${dir}/`)) &&
    /\.tsx?$/.test(path) &&
    !/\.test\.tsx?$/.test(path)
  );
}
export function isGuardedCss(path) {
  return GUARDED_DIRS.some((dir) => path.startsWith(`${dir}/`)) && path.endsWith(".css");
}

/** Every violation in the tree: `Map<kind, Map<path, count>>`. */
export function scanTree() {
  const result = new Map(ALL_KINDS.map((kind) => [kind, new Map()]));
  for (const dir of GUARDED_DIRS) {
    for (const full of walk(join(WEB_ROOT, dir), [])) {
      const path = webPath(full);
      let hits = [];
      if (isGuardedTs(path)) hits = detectTs(readFileSync(full, "utf8"), full);
      else if (isGuardedCss(path)) {
        const css = readFileSync(full, "utf8");
        hits = [...detectCss(css), ...detectActionsCss(css)];
      }
      for (const hit of hits) {
        const byPath = result.get(hit.kind);
        byPath.set(path, (byPath.get(path) ?? 0) + 1);
      }
    }
  }
  return result;
}

export function loadAllowlist() {
  return JSON.parse(readFileSync(join(WEB_ROOT, "ui-guards/allowlist.json"), "utf8"));
}
export function loadBaseline() {
  return JSON.parse(readFileSync(join(WEB_ROOT, "ui-guards/baseline.json"), "utf8"));
}
