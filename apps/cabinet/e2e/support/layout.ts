import { createRequire } from 'node:module';
import path from 'node:path';

import { expect, type Page } from '@playwright/test';

import { checkGeometry } from './geometry';

const require = createRequire(import.meta.url);
const AXE_PATH = require.resolve('axe-core/axe.min.js');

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
  await checkGeometry(page, name, { strict: true });
  const width = page.viewportSize()?.width ?? 0;
  const dir = process.env.CAB_SCREENS_DIR;
  if (dir) await page.screenshot({ path: path.join(dir, `${name}-${width}.png`) });
  expect.soft(await axe(page), `axe at «${name}» ${width}`).toEqual([]);
}
