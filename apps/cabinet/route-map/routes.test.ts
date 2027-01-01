/// <reference types="node" />
// Route map of the Cabinet for the servers that build links (`packages/contracts/web-routes/cabinet.json`): the routes of
// `app/routes.tsx` and the query parameters each page reads. Generated here (`npm run gen:routes`), never written by hand;
// `scripts/check_web_links.py` holds the servers to it.
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

import { createReader, serialize } from '../../../packages/contracts/web-routes/query-reads.mjs';

// Outside `src/`: the image build type-checks all of `src/` from `apps/cabinet` alone.
const CABINET = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const SRC = resolve(CABINET, 'src');
const TARGET = resolve(CABINET, '../../packages/contracts/web-routes/cabinet.json');

/** Old addresses a page itself sends on to the current one: the servers must not build them. */
const RETIRED = ['/requests?view'];

const reader = createReader<ts.SourceFile>(ts, {
  aliases: { '@/': `${SRC}/` },
  skip: (path) => /\/mocks\/|\.d\.ts$/.test(path),
});

function routeMap() {
  const routes = resolve(SRC, 'app/routes.tsx');
  const file = reader.parse(routes);
  const found: { path: string; query: string[] }[] = [];
  const property = (node: ts.ObjectLiteralExpression, name: string) =>
    node.properties.find(
      (item): item is ts.PropertyAssignment => ts.isPropertyAssignment(item) && item.name.getText() === name,
    )?.initializer;
  const visit = (node: ts.Node) => {
    if (ts.isObjectLiteralExpression(node)) {
      const path = property(node, 'path');
      if (path && ts.isStringLiteral(path) && path.text !== '*') {
        const files: string[] = [];
        const collect = (element: ts.Node) => {
          if (ts.isJsxSelfClosingElement(element) || ts.isJsxOpeningElement(element)) {
            const target = file.imports.get(element.tagName.getText());
            if (target) files.push(target);
          }
          ts.forEachChild(element, collect);
        };
        const element = property(node, 'element');
        if (element) collect(element);
        // `/` is the guard `HomeRedirect`: it renders the home page
        found.push({ path: path.text, query: reader.reads(files) });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(file.source);
  return { routes: found, retired: RETIRED };
}

describe('route map for the servers', () => {
  it('packages/contracts/web-routes/cabinet.json matches the sources (npm run gen:routes)', () => {
    const text = serialize({ app: 'cabinet', generatedBy: 'apps/cabinet: npm run gen:routes', ...routeMap() });
    if (process.env.GEN_ROUTES) writeFileSync(TARGET, text);
    expect(text, 'route map is stale: cd apps/cabinet && npm run gen:routes').toBe(readFileSync(TARGET, 'utf8'));
  });
});
