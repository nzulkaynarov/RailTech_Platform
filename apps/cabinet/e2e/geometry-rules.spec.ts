/**
 * CAB-LAYOUT-2 · the check is alive: a defect planted on a real screen is reported by the Cabinet's own harness. A
 * missing import, an empty kit or a list that swallows everything would keep the walk green; this test would not.
 */
import { expect, test } from '@playwright/test';

import { assessScreen, checkGeometry } from './support/geometry';
import { prepare } from './support/session';

/** Two stuck buttons, a field lower than the touch norm and a cut word, put on top of the page (React re-renders would drop them from inside). */
const PLANTED = `<div style="display:flex;padding:8px"><button style="border:1px solid #888;height:44px">Planted one</button><button style="border:1px solid #888;height:44px">Planted two</button></div>
  <input data-slot="input" aria-label="Planted field" style="height:32px;min-height:0;border:1px solid #888">
  <div style="width:40px;overflow:hidden;white-space:nowrap">Planted-long-unbroken-word</div>`;

test('a planted defect is reported and fails the check', async ({ page }, info) => {
  await prepare(page, false);
  await page.goto('/requests');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await page.evaluate((html) => document.body.insertAdjacentHTML('afterbegin', html), PLANTED);

  const rules = (await assessScreen(page)).fresh.filter((line) => /planted/i.test(line)).map((line) => line.split(' | ')[1]);
  expect(rules).toContain('buttons-stuck');
  expect(rules).toContain('cut-text');
  if (info.project.name !== 'desktop') expect(rules).toContain('touch-height');
});

// The same defect through the check of a screenshot point: it must fail the test.
test('the check of a screen fails on a planted defect', async ({ page }) => {
  test.fail();
  test.skip(Boolean(process.env.GEOMETRY_UPDATE), 'the update run records, it does not judge');
  await prepare(page, false);
  await page.goto('/requests');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await page.evaluate((html) => document.body.insertAdjacentHTML('afterbegin', html), PLANTED);
  await checkGeometry(page, 'planted');
});

// A screen that stays on a skeleton must not pass the walk as a clean one.
test('a screen stuck in loading fails the walk', async ({ page }) => {
  test.fail();
  await prepare(page, false);
  await page.goto('/requests');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await page.evaluate(() => document.body.insertAdjacentHTML('afterbegin', '<div aria-busy="true">Loading</div>'));
  await checkGeometry(page, 'stuck', { strict: true });
});
