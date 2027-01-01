// Route map of the Platform for the servers that build links (`packages/contracts/web-routes/platform.json`): the routes
// of the sources, the query parameters each screen reads and the addresses that are no longer current. The file is
// generated here (`pnpm gen:routes`) and never written by hand; `scripts/check_web_links.py` holds the servers to it.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { describe, expect, it } from "vitest";

import { createReader, serialize } from "../../../../packages/contracts/web-routes/query-reads.mjs";
import { TABS as HELP_TABS } from "../src/features/help/tabs";
import { retiredSettingsAddresses } from "../src/modules/admin/redirects";
import {
  legacyKindSearch,
  RETIRED_COUNTERPARTY_ADDRESSES,
} from "../src/modules/crm/clients/counterpartyViews";
import { LEGACY_REDIRECTS, legacyPath } from "../src/modules/legacyRedirects";
import { MODULES } from "../src/modules/registry";

// Outside `src/`: the image is built from `apps/platform/web` alone, and its type check must not reach `packages/`.
const WEB = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SRC = resolve(WEB, "src");
const TARGET = resolve(WEB, "../../../packages/contracts/web-routes/platform.json");

const reader = createReader<ts.SourceFile>(ts, {
  // Redirect tables read old parameters to drop them — that is not a screen reading them.
  skip: (path) =>
    /\/(legacyRedirects|redirects)\.ts$|\/generated\/|\/mocks\/|\/module\.ts$/.test(path),
});
const source = (path: string) => resolve(SRC, path);

/** Section key -> files of the components its branch of `modules/<code>/index.tsx` renders. */
function screens(code: string): Map<string, { files: Set<string>; detail: boolean }> {
  const index = source(`modules/${code}/index.tsx`);
  const file = reader.parse(index);
  const found = new Map<string, { files: Set<string>; detail: boolean }>();
  const add = (key: string, root: ts.Node, detail: boolean) => {
    const entry = found.get(key) ?? { files: new Set<string>(), detail };
    const visit = (node: ts.Node) => {
      if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
        const target = file.imports.get(node.tagName.getText());
        if (target && !target.includes("/app/")) entry.files.add(target);
        // a lazy screen is declared in the index itself
        if (node.tagName.getText() === "SummaryPage") {
          entry.files.add(source(`modules/${code}/SummaryPage.tsx`));
        }
      }
      ts.forEachChild(node, visit);
    };
    visit(root);
    if (entry.files.size > 0) found.set(key, entry);
  };
  const keys = (condition: ts.Node): string[] => {
    const list: string[] = [];
    const visit = (node: ts.Node) => {
      if (
        ts.isBinaryExpression(node) &&
        node.operatorToken.kind === ts.SyntaxKind.EqualsEqualsEqualsToken &&
        /(^|section\.)key$/.test(node.left.getText()) &&
        ts.isStringLiteral(node.right)
      ) {
        list.push(node.right.text);
      }
      ts.forEachChild(node, visit);
    };
    visit(condition);
    return list;
  };
  const visit = (node: ts.Node) => {
    if (ts.isIfStatement(node) || ts.isConditionalExpression(node)) {
      const condition = ts.isIfStatement(node) ? node.expression : node.condition;
      const branch = ts.isIfStatement(node) ? node.thenStatement : node.whenTrue;
      const detail = !condition.getText().includes("!match.objectId");
      for (const key of keys(condition)) add(key, branch, detail);
    }
    // `const PAGES = { roles: RolesPage, … }` of the Settings module
    if (
      ts.isVariableDeclaration(node) &&
      node.name.getText() === "PAGES" &&
      node.initializer &&
      ts.isObjectLiteralExpression(node.initializer)
    ) {
      for (const property of node.initializer.properties) {
        if (!ts.isPropertyAssignment(property)) continue;
        const target = file.imports.get(property.initializer.getText());
        if (target) found.set(property.name.getText(), { files: new Set([target]), detail: true });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(file.source);
  return found;
}

function routeMap() {
  // The window of a card (`?panel`, `?tab`) is the shell's and works on every section.
  const shell = reader.ownReads(source("app/shell/usePanels.ts"));
  const routes = new Map<string, Set<string>>();
  const add = (path: string, query: Iterable<string>) => {
    const set = routes.get(path) ?? new Set<string>();
    for (const name of query) set.add(name);
    routes.set(path, set);
  };
  const page = (path: string, ...files: string[]) => {
    add(path, reader.reads(files.map(source)));
  };

  add("/", []);
  page("/login", "app/auth/LoginPage.tsx");
  page("/forgot-password", "app/auth/ForgotPasswordPage.tsx");
  page("/reset-password", "app/auth/ResetPasswordPage.tsx");
  page("/setup", "app/auth/SetupPage.tsx");
  page("/change-password", "app/auth/ChangePasswordPage.tsx");
  page("/me", "features/profile/ProfilePage.tsx");
  page("/help", "features/help/HelpPage.tsx");
  for (const tab of HELP_TABS)
    if (tab !== "start") page(`/help/${tab}`, "features/help/HelpPage.tsx");
  page("/help/articles/:slug", "features/help/HelpPage.tsx");
  page("/help/requests/:number", "features/help/HelpPage.tsx");

  for (const module of MODULES) {
    const found = screens(module.code);
    for (const section of module.sections) {
      const screen = found.get(section.key);
      // a section without a screen of its own is «Страница не найдена»
      if (!screen) continue;
      const query = [...reader.reads([...screen.files]), ...shell];
      add(section.path.split("?")[0] ?? "", query);
      if (section.detail && screen.detail) add(section.detail, query);
    }
  }

  const retired = [
    ...LEGACY_REDIRECTS.flatMap((entry) => entry.retired),
    ...retiredSettingsAddresses(),
    ...RETIRED_COUNTERPARTY_ADDRESSES,
  ];
  // an address the redirect table takes away is not a route (`/crm/leads/:id`, `/eds/drafts`)
  for (const address of retired) if (!address.includes("?")) routes.delete(address);
  return {
    routes: [...routes].map(([path, query]) => ({ path, query: [...query].sort() })),
    retired: [...retired].sort(),
  };
}

const sample = (address: string) => {
  const [path = "", condition = ""] = address.split("?");
  const query = new URLSearchParams(condition);
  for (const [key, value] of [...query]) if (value === "") query.set(key, "1");
  const text = query.toString();
  return { path: path.replace(/:[A-Za-z]+/g, "1"), search: text ? `?${text}` : "" };
};

describe("route map for the servers", () => {
  it("every address declared as retired is really redirected", () => {
    const stale = [...LEGACY_REDIRECTS.flatMap((e) => e.retired), ...retiredSettingsAddresses()]
      .map(sample)
      .filter(({ path, search }) => legacyPath(path, search) === undefined);
    expect(stale).toEqual([]);
    for (const address of RETIRED_COUNTERPARTY_ADDRESSES) {
      expect(legacyKindSearch(new URLSearchParams(sample(address).search))).toBeDefined();
    }
  });

  it("packages/contracts/web-routes/platform.json matches the sources (pnpm gen:routes)", () => {
    const text = serialize({
      app: "platform",
      generatedBy: "apps/platform/web: pnpm gen:routes",
      ...routeMap(),
    });
    if (process.env.GEN_ROUTES) writeFileSync(TARGET, text);
    expect(text, "route map is stale: cd apps/platform/web && pnpm gen:routes").toBe(
      readFileSync(TARGET, "utf8"),
    );
  });
});
