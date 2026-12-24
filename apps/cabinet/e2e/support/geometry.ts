import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, test, type Page } from '@playwright/test';

// One code of the layout rules for both frontends: the file has no imports, so it is taken from the Platform as is.
// Only e2e code may import it: the image build sees `apps/cabinet` alone (scripts/tests/test_cabinet_image_build.py).
import { collectGeometry, type Geometry } from '../../../platform/web/e2e/support/geometry.browser';
import { CABINET_KIT } from './kit';

/** `{ "<project> › <test title>": [violation key, …] }` — one file per spec, written by the reporter only. */
export type SpecBaseline = Record<string, string[]>;

export const BASELINE_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', 'geometry-baseline');
export const GEOMETRY_ATTACHMENT = 'geometry';

const read = (page: Page): Promise<Geometry> => page.evaluate(collectGeometry, CABINET_KIT);

const signature = (geometry: Geometry): string =>
  [geometry.screen, String(geometry.size), ...geometry.violations.map((v) => `${v.rule}|${v.element}`).sort()].join('\n');

/**
 * The screen is drawn: no requests, fonts, skeletons or toasts, and two readings in a row agree. Every wait is capped:
 * a screen that keeps a request open or a toast up is measured as it stands.
 */
async function settled(page: Page): Promise<Geometry> {
  const cap = { timeout: 5000 };
  await page.waitForLoadState('networkidle', { timeout: 3000 }).catch(() => undefined);
  await page.evaluate(() => document.fonts.ready.then(() => null));
  await page.locator('[aria-busy="true"]:visible, [data-slot="skeleton"]:visible').first().waitFor({ state: 'detached', ...cap }).catch(() => undefined);
  await page.locator('[data-sonner-toast]').first().waitFor({ state: 'detached', ...cap }).catch(() => undefined);
  let last = await read(page);
  for (let attempt = 0; attempt < 20; attempt += 1) {
    await page.waitForTimeout(150);
    const next = await read(page);
    const same = signature(next) === signature(last);
    last = next;
    if (same) break;
  }
  return last;
}

let known: Set<string> | null = null;

/** Every violation already in the list, whichever test recorded it. */
function knownViolations(): Set<string> {
  if (known) return known;
  known = new Set();
  if (!existsSync(BASELINE_DIR)) return known;
  for (const file of readdirSync(BASELINE_DIR)) {
    if (!file.endsWith('.json')) continue;
    const spec = JSON.parse(readFileSync(join(BASELINE_DIR, file), 'utf8')) as SpecBaseline;
    for (const keys of Object.values(spec)) for (const key of keys) known.add(key);
  }
  return known;
}

export interface Assessment {
  /** every key found, for the list */
  keys: string[];
  /** violations that are not in the list: the test fails */
  fresh: string[];
}

/** Measures the settled screen and sorts out what is not in the list. */
export async function assessScreen(page: Page): Promise<Assessment> {
  const { screen, violations } = await settled(page);
  const found = violations.map((v) => ({ key: `${screen} | ${v.rule} | ${v.element}`, detail: v.detail }));
  const list = knownViolations();
  return {
    keys: found.map(({ key }) => key),
    fresh: found.filter(({ key }) => !list.has(key)).map(({ key, detail }) => `${key} (${detail})`),
  };
}

/** The check of every screenshot point: a violation that is not in the list fails the test (softly, the walk goes on). */
export async function checkGeometry(page: Page, name: string): Promise<void> {
  const { keys, fresh } = await assessScreen(page);
  await test.info().attach(GEOMETRY_ATTACHMENT, { body: JSON.stringify(keys), contentType: 'application/json' });
  if (process.env.GEOMETRY_UPDATE) return;
  expect
    .soft(fresh, `new layout violations at «${name}» (ui-standard.md, «Как стандарт проверяется»)`)
    .toEqual([]);
}
