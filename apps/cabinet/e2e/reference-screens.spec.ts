/**
 * UI-REF-1 · the reference screens of the Cabinet (docs/architecture/ui-reference-screens.md) on the portal mock. In the
 * usual run it is the layout check and axe only; with CAB_SCREENS_DIR it also writes the shots. Regenerate with
 * `npm run reference-screens`. It runs in the layout config: the desktop project takes 1512 and 1920, the phone project 390.
 */
import { expect, test } from '@playwright/test';

import { assessScreen } from './support/geometry';
import { checkScreen } from './support/layout';
import { prepare } from './support/session';

// `reference: false` — the screen waits for a new layout: known violations are allowed, the shot is the "before".
const SCREENS = [
  { name: 'home', reference: true, path: '/' },
  { name: 'request', reference: true, path: '/requests/501' },
  { name: 'quote', reference: false, path: '/quotes/301' },
  { name: 'deliveries', reference: true, path: '/deliveries' },
  { name: 'documents', reference: true, path: '/documents' },
];

const SIZES = {
  desktop: [
    { width: 1512, height: 982 },
    { width: 1920, height: 1080 },
  ],
  phone: [{ width: 390, height: 844 }],
};

for (const screen of SCREENS) {
  test(`reference ${screen.name}`, async ({ page }, info) => {
    const sizes = SIZES[info.project.name as keyof typeof SIZES] ?? [];
    test.skip(sizes.length === 0, 'the reference widths are 1512, 1920 and 390');
    await prepare(page, false);
    for (const size of sizes) {
      await page.setViewportSize(size);
      await page.goto(screen.path);
      await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();
      await checkScreen(page, screen.name);
      if (screen.reference) {
        const { keys } = await assessScreen(page);
        expect.soft(keys, `a reference screen has no layout violations: ${screen.name}`).toEqual([]);
      }
    }
  });
}
