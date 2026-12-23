import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

/**
 * Введённое на одной записи не должно попасть в другую (RECORD-KEY-1). Компонент, который сам грузит запись по своему
 * свойству (`useGetX(id)`), React переиспользует при смене записи вместе с набранным текстом — поэтому на месте вызова ему
 * нужен `key` этой записи. Карточки по адресу (`/раздел/:номер`) получают его разом в каркасе (`recordRouteKey`); такие
 * вызовы перечислены здесь с причиной.
 */
const SRC = join(__dirname, "..");

/** `файл Компонент` — почему `key` не нужен */
const BY_ADDRESS = "карточка по адресу: ключ даёт каркас";
const COVERED: Record<string, string> = {
  "modules/eds/new/NewDocumentPage.tsx LetterPdfPanel":
    "номер появляется с первым сохранением той же формы: key пересоздал бы панель; другой документ — другая форма",
  "app/RequireAccess.tsx Forbidden": "не запись: текст отказа по правилу доступа",
  "features/tickets/MyRequests.tsx MyRequest": "номер из адреса `/help/…`, формы нет",
  "modules/admin/index.tsx EmployeeCapabilitiesPage": BY_ADDRESS,
  "modules/admin/integrations/TelegramPanel.tsx TelegramBody": "один бот, не запись списка",
  "modules/admin/signing/SigningPage.tsx AuthorityDrawer":
    "окно с маской: другую запись не выбрать; после сохранения оно само переходит в запись и держит ошибку файла",
  "modules/crm/request/CreateRequest.tsx RequestForm":
    "`CreateRequest` несёт key у всех вызывающих",
  "modules/crm/request/RequestForm.tsx Created": "итог только что отправленной формы",
  "modules/eds/approvals/ApprovalsScreen.tsx MemoView": BY_ADDRESS,
  "modules/eds/drafts/DraftsScreen.tsx QuoteView": BY_ADDRESS,
  "modules/eds/imports/ImportWindow.tsx ImportDone": "итог только что загруженного файла",
  "modules/eds/inbox/InboxScreen.tsx LetterView": BY_ADDRESS,
  "modules/eds/index.tsx TasksScreen": BY_ADDRESS,
  "modules/eds/mail/MailScreen.tsx MailView": BY_ADDRESS,
  "modules/eds/payments/PaymentsScreen.tsx MemoView": BY_ADDRESS,
  "modules/eds/payments/PaymentsScreen.tsx PaymentView": BY_ADDRESS,
  "modules/eds/projects/ProjectView.tsx MissingItems": "внутри карточки проекта, у неё key",
  "modules/eds/projects/ProjectsScreen.tsx ProjectView": BY_ADDRESS,
  "modules/erp/index.tsx CalcScreen": BY_ADDRESS,
  "modules/erp/index.tsx OrderScreen": BY_ADDRESS,
  "modules/erp/stock/OrderScreen.tsx OrderPartnerLinks": "внутри карточки заказа по адресу",
  "modules/erp/stock/OrderScreen.tsx ReceiveModal": "внутри карточки заказа по адресу",
};

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx$/.test(entry.name) && !entry.name.includes(".test.") ? [path] : [];
  });
}

const parse = (path: string, text = readFileSync(path, "utf8")) =>
  ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);

function walk(node: ts.Node, visit: (node: ts.Node) => void): void {
  visit(node);
  node.forEachChild((child) => {
    walk(child, visit);
  });
}

function names(node: ts.Node): Set<string> {
  const found = new Set<string>();
  walk(node, (child) => {
    if (ts.isIdentifier(child)) found.add(child.text);
  });
  return found;
}

/** Компоненты, у которых аргумент `useGet…` собран из их свойств (в том числе через промежуточную константу). */
function recordLoaders(file: ts.SourceFile): Map<string, string[]> {
  const loaders = new Map<string, string[]>();
  walk(file, (node) => {
    if (!ts.isFunctionDeclaration(node) || !node.name || !/^[A-Z]/.test(node.name.text)) return;
    const pattern = node.parameters[0]?.name;
    if (!pattern || !ts.isObjectBindingPattern(pattern) || !node.body) return;
    // `{ letterRef: ref }` — снаружи свойство называется `letterRef`, внутри `ref`
    const bound = pattern.elements.flatMap((e) =>
      ts.isIdentifier(e.name) ? [[e.name.text, (e.propertyName ?? e.name).getText()] as const] : [],
    );
    const source = new Map<string, string[]>(bound.map(([local, outer]) => [local, [outer]]));
    const used = new Set<string>();
    walk(node.body, (child) => {
      if (ts.isVariableDeclaration(child) && ts.isIdentifier(child.name) && child.initializer) {
        const origin = [...names(child.initializer)].flatMap((n) => source.get(n) ?? []);
        if (origin.length > 0) source.set(child.name.text, origin);
      }
      if (ts.isCallExpression(child) && /^useGet[A-Z]/.test(child.expression.getText())) {
        const first = child.arguments[0];
        if (first) {
          for (const n of names(first)) for (const prop of source.get(n) ?? []) used.add(prop);
        }
      }
    });
    if (used.size > 0) loaders.set(node.name.text, [...used]);
  });
  return loaders;
}

/** Откуда в файле взялось имя компонента: объявлен здесь или пришёл относительным импортом. */
function declaredIn(file: ts.SourceFile, name: string): string {
  for (const statement of file.statements) {
    if (!ts.isImportDeclaration(statement)) continue;
    const bindings = statement.importClause?.namedBindings;
    if (!bindings || !ts.isNamedImports(bindings)) continue;
    if (!bindings.elements.some((e) => e.name.text === name)) continue;
    const from = (statement.moduleSpecifier as ts.StringLiteral).text;
    return `${resolve(dirname(file.fileName), from)}.tsx`;
  }
  return file.fileName;
}

function unkeyed(file: ts.SourceFile, loaders: ReadonlyMap<string, string[]>): string[] {
  const found: string[] = [];
  walk(file, (node) => {
    if (!ts.isJsxOpeningElement(node) && !ts.isJsxSelfClosingElement(node)) return;
    const name = node.tagName.getText();
    const props = loaders.get(`${declaredIn(file, name)} ${name}`);
    if (!props) return;
    const attributes = node.attributes.properties.filter(ts.isJsxAttribute);
    if (attributes.some((a) => a.name.getText() === "key")) return;
    // свойства, по которым компонент грузит запись, на этом месте не заданы — грузить нечего
    if (!attributes.some((a) => props.includes(a.name.getText()))) return;
    found.push(name);
  });
  return found;
}

/** Свойства, которыми форме передают запись, выбранную в списке. */
const RECORD_PROPS = new Set(
  "row item brand brigade contact offer doc code template line rowId".split(" "),
);
const EDITOR = /(Form|Editor|Modal|Panel|Sheet|Drawer|Dialog)$/;

/** Формы, куда запись приходит из состояния списка: выбрали другую строку — форма та же, поля прежние. */
function unkeyedEditors(file: ts.SourceFile): string[] {
  const state = new Set<string>();
  walk(file, (node) => {
    if (
      ts.isVariableDeclaration(node) &&
      ts.isArrayBindingPattern(node.name) &&
      /^use(State|EditParam)\b/.test(node.initializer?.getText() ?? "")
    ) {
      const first = node.name.elements[0];
      if (first) state.add(first.getText());
    }
  });
  const found: string[] = [];
  walk(file, (node) => {
    if (!ts.isJsxOpeningElement(node) && !ts.isJsxSelfClosingElement(node)) return;
    const name = node.tagName.getText();
    if (!EDITOR.test(name)) return;
    const attributes = node.attributes.properties.filter(ts.isJsxAttribute);
    if (attributes.some((a) => a.name.getText() === "key")) return;
    const fromState = attributes.some(
      (a) =>
        RECORD_PROPS.has(a.name.getText()) &&
        a.initializer !== undefined &&
        [...names(a.initializer)].some((n) => state.has(n)),
    );
    if (fromState) found.push(name);
  });
  return found;
}

describe("Форма записи не переезжает на соседнюю запись", () => {
  const files = sources(SRC).filter((f) => !/\/(dev|test|mocks)\//.test(f));
  const parsed = files.map((path) => parse(path));
  const loaders = new Map(
    parsed.flatMap((file) =>
      [...recordLoaders(file)].map(([name, props]) => [`${file.fileName} ${name}`, props] as const),
    ),
  );

  it("проверка видит и ключ, и его отсутствие", () => {
    const sample = parse(
      "sample.tsx",
      `function Card({ id }: { id: number }) { const q = useGetThing(id); return null; }
       const a = <Card id={1} />; const b = <Card key={2} id={2} />;`,
    );
    expect([...recordLoaders(sample)]).toEqual([["Card", ["id"]]]);
    expect(unkeyed(sample, new Map([["sample.tsx Card", ["id"]]]))).toEqual(["Card"]);
  });

  it("каждый вызов компонента, грузящего запись, несёт key или назван в списке с причиной", () => {
    const missing = parsed.flatMap((file) =>
      unkeyed(file, loaders).map((name) => `${relative(SRC, file.fileName)} ${name}`),
    );
    expect([...new Set(missing)].sort()).toEqual(Object.keys(COVERED).sort());
  });

  it("форма, открытая по строке списка, несёт key этой строки", () => {
    const sample = parse(
      "sample.tsx",
      `function List() { const [editing] = useState(null);
       return <><BrandForm brand={editing} /><BrandForm key="x" brand={editing} /></>; }`,
    );
    expect(unkeyedEditors(sample)).toEqual(["BrandForm"]);
    const missing = parsed.flatMap((file) =>
      unkeyedEditors(file).map((name) => `${relative(SRC, file.fileName)} ${name}`),
    );
    expect(missing).toEqual([]);
  });
});
