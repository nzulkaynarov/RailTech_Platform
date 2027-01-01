// Which query parameters a screen reads: every `.get("x")`, `.has("x")`, `.getAll("x")` on an address-like object in the
// screen's files and everything they import. Shared by the route map generators of the Platform and the Cabinet web apps;
// the caller passes its own `typescript`, so this folder needs no install.
import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, resolve } from "node:path";

const RECEIVER = /^(params|query|search|searchParams|next|current|prev|copy|from|have)$/;

export function createReader(ts, { aliases = {}, skip = () => false } = {}) {
  const files = new Map();

  function locate(base) {
    for (const path of [base, `${base}.ts`, `${base}.tsx`, `${base}/index.ts`, `${base}/index.tsx`]) {
      if (existsSync(path) && statSync(path).isFile()) return path;
    }
    return undefined;
  }

  function resolveImport(fromFile, specifier) {
    if (specifier.startsWith(".")) return locate(resolve(dirname(fromFile), specifier));
    for (const [prefix, dir] of Object.entries(aliases)) {
      if (specifier.startsWith(prefix)) return locate(resolve(dir, specifier.slice(prefix.length)));
    }
    return undefined;
  }

  function parse(path) {
    let file = files.get(path);
    if (file) return file;
    const source = ts.createSourceFile(path, readFileSync(path, "utf8"), ts.ScriptTarget.Latest, true);
    file = { source, imports: new Map(), dependencies: [], constants: new Map() };
    files.set(path, file);

    const depend = (specifier) => {
      const target = resolveImport(path, specifier);
      if (target && /\.tsx?$/.test(target)) file.dependencies.push(target);
      return target;
    };
    const visit = (node) => {
      if (ts.isImportDeclaration(node) && !node.importClause?.isTypeOnly) {
        const target = depend(node.moduleSpecifier.text);
        const names = node.importClause?.namedBindings;
        if (target && node.importClause?.name) file.imports.set(node.importClause.name.text, target);
        if (target && names && ts.isNamedImports(names)) {
          for (const element of names.elements) file.imports.set(element.name.text, target);
        }
      } else if (ts.isExportDeclaration(node) && node.moduleSpecifier && !node.isTypeOnly) {
        depend(node.moduleSpecifier.text);
      } else if (
        ts.isCallExpression(node) &&
        node.expression.kind === ts.SyntaxKind.ImportKeyword &&
        node.arguments[0] &&
        ts.isStringLiteral(node.arguments[0])
      ) {
        depend(node.arguments[0].text);
      } else if (
        (ts.isVariableDeclaration(node) || ts.isParameter(node)) &&
        ts.isIdentifier(node.name) &&
        node.initializer
      ) {
        file.constants.set(node.name.text, node.initializer);
      }
      ts.forEachChild(node, visit);
    };
    visit(source);
    return file;
  }

  /** The string behind `"x"`, a constant `X = "x"` (local or imported) or a parameter with such a default. */
  function text(path, node, depth = 0) {
    if (!node || depth > 4) return undefined;
    if (ts.isStringLiteralLike(node)) return node.text;
    if (ts.isAsExpression(node)) return text(path, node.expression, depth + 1);
    if (!ts.isIdentifier(node)) return undefined;
    const file = parse(path);
    const local = file.constants.get(node.text);
    if (local) return text(path, local, depth + 1);
    const target = file.imports.get(node.text);
    if (!target) return undefined;
    const value = parse(target).constants.get(node.text);
    return value ? text(target, value, depth + 1) : undefined;
  }

  function ownReads(path) {
    const names = new Set();
    const visit = (node) => {
      if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
        const { name, expression } = node.expression;
        const receiver = ts.isPropertyAccessExpression(expression) ? expression.name : expression;
        const addressLike =
          (ts.isIdentifier(receiver) && RECEIVER.test(receiver.text)) ||
          (ts.isElementAccessExpression(expression) &&
            expression.expression.getText().startsWith("useSearchParams"));
        if (addressLike && /^(get|has|getAll)$/.test(name.text)) {
          const value = text(path, node.arguments[0]);
          if (value) names.add(value);
        }
      }
      ts.forEachChild(node, visit);
    };
    visit(parse(path).source);
    return names;
  }

  /** Sorted parameter names read by these files and their imports. */
  function reads(entries) {
    const seen = new Set();
    const names = new Set();
    const queue = [...entries];
    while (queue.length > 0) {
      const path = queue.pop();
      if (seen.has(path) || skip(path)) continue;
      seen.add(path);
      for (const name of ownReads(path)) names.add(name);
      queue.push(...parse(path).dependencies);
    }
    return [...names].sort();
  }

  return { parse, reads, ownReads, resolveImport, text };
}

/** The committed file: stable order, one entry per line — a diff shows exactly the route that changed. */
export function serialize({ app, generatedBy, routes, retired }) {
  const rows = (list) => list.map((row) => `    ${JSON.stringify(row)}`).join(",\n");
  const sorted = [...routes].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  return `{\n  "app": ${JSON.stringify(app)},\n  "generatedBy": ${JSON.stringify(generatedBy)},\n  "routes": [\n${rows(sorted)}\n  ],\n  "retired": [\n${rows(retired.map((address) => address))}\n  ]\n}\n`;
}
