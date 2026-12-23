import { createRequire } from 'node:module';
import path from 'node:path';

import { expect, type Page } from '@playwright/test';

// One code of the layout rules for both frontends: the file has no imports, so it is taken from the Platform as is.
import { collectGeometry, type Geometry } from '../../../platform/web/e2e/support/geometry.browser';
import { CABINET_KIT } from './kit';

const require = createRequire(import.meta.url);
const AXE_PATH = require.resolve('axe-core/axe.min.js');

const read = (page: Page): Promise<Geometry> => page.evaluate(collectGeometry, CABINET_KIT);

const signature = (geometry: Geometry): string =>
  [String(geometry.size), ...geometry.violations.map((v) => `${v.rule}|${v.element}`).sort()].join('\n');

/** The screen is drawn: no requests, fonts, skeletons or toasts, and two readings in a row agree. */
async function settled(page: Page): Promise<Geometry> {
  await page.waitForLoadState('networkidle');
  await page.evaluate(() => document.fonts.ready.then(() => null));
  await expect(page.locator('[aria-busy="true"]:visible, [data-slot="skeleton"]:visible')).toHaveCount(0);
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(0);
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

async function axe(page: Page): Promise<string[]> {
  await page.addScriptTag({ path: AXE_PATH });
  return page.evaluate(async () => {
    const runner = (window as unknown as { axe: { run: (context: Document) => Promise<{ violations: Array<{ id: string; impact: string | null; nodes: Array<{ target: unknown[] }> }> }> } }).axe;
    const result = await runner.run(document);
    return result.violations
      .filter((v) => v.impact === 'serious' || v.impact === 'critical')
      .map((v) => `${v.id}: ${String(v.nodes[0]?.target[0])} (${v.nodes.length})`);
  });
}

/** Layout and axe of the screen that is open; a picture of it when CAB_SCREENS_DIR is set. */
export async function checkScreen(page: Page, name: string): Promise<void> {
  const { violations } = await settled(page);
  const width = page.viewportSize()?.width ?? 0;
  const dir = process.env.CAB_SCREENS_DIR;
  if (dir) await page.screenshot({ path: path.join(dir, `${name}-${width}.png`), fullPage: true });
  expect
    .soft(violations.map((v) => `${v.rule} | ${v.element} (${v.detail})`), `layout at «${name}» ${width}`)
    .toEqual([]);
  expect.soft(await axe(page), `axe at «${name}» ${width}`).toEqual([]);
}
