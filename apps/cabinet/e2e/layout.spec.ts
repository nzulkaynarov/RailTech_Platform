/**
 * CAB-LAYOUT-1 · every screen of the Cabinet on the portal mock at 1512, 820 (touch) and 390 (touch): the shared layout
 * rules and axe. `npm run test:e2e:layout`.
 * Violations already known are listed in `geometry-baseline/`; `GEOMETRY_UPDATE=1` rewrites the list.
 */
import { expect, test } from '@playwright/test';

import { checkScreen } from './support/layout';
import { prepare } from './support/session';

const SCREENS: Array<{ name: string; path: string; guest?: boolean }> = [
  { name: 'home', path: '/' },
  { name: 'requests', path: '/requests' },
  { name: 'request-new', path: '/requests/new' },
  { name: 'request', path: '/requests/501' },
  { name: 'quotes', path: '/quotes' },
  { name: 'quote', path: '/quotes/301' },
  { name: 'catalog', path: '/catalog' },
  { name: 'catalog-item', path: '/catalog/101' },
  { name: 'deliveries', path: '/deliveries' },
  { name: 'contracts', path: '/contracts' },
  { name: 'invoices', path: '/invoices' },
  { name: 'acts', path: '/acts' },
  { name: 'letters', path: '/letters' },
  { name: 'documents', path: '/documents' },
  { name: 'messages', path: '/messages' },
  { name: 'company', path: '/company' },
  { name: 'team', path: '/team' },
  { name: 'profile', path: '/profile' },
  { name: 'deal', path: '/deals/48' },
  { name: 'login', path: '/login', guest: true },
  { name: 'doc-link', path: '/d/live-token-0123456789', guest: true },
];

/** Windows of the deal path: what the client opens to answer. A window is a screen of its own for the rules. */
const WINDOWS: Array<{ name: string; path: string; button: string }> = [
  { name: 'quote-accept', path: '/quotes/301', button: 'Принять' },
  { name: 'quote-decline', path: '/quotes/301', button: 'Отклонить' },
  { name: 'invoice-paid', path: '/invoices', button: 'Я оплатил: счёт S-2026-0118' },
  { name: 'contract-accept', path: '/contracts', button: 'Принять редакцию договора D-2026-0048' },
  { name: 'delivery-remark', path: '/deliveries', button: 'Есть замечания по позиции Редуктор червячный NMRV 063' },
  { name: 'act-accept', path: '/acts', button: 'Принять акт A-2026-0090' },
];

for (const window of WINDOWS) {
  test(`window ${window.name}`, async ({ page }) => {
    await prepare(page, false);
    await page.goto(window.path);
    await page.getByRole('button', { name: window.button, exact: true }).first().click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await checkScreen(page, window.name);
  });
}

for (const screen of SCREENS) {
  test(screen.name, async ({ page }) => {
    await prepare(page, screen.guest ?? false);
    await page.goto(screen.path);
    await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();
    await checkScreen(page, screen.name);
  });
}

/** Three defects the shared rules do not see (found by eye on the stand, 2026-12-23). */
test('tablet: the search of a list is not pushed to the right on a line of its own', async ({ page }, info) => {
  test.skip(info.project.name !== 'tablet');
  await prepare(page, false);
  for (const path of ['/requests', '/documents']) {
    await page.goto(path);
    const toolbar = page.getByTestId('list-toolbar');
    const [bar, search] = [await toolbar.boundingBox(), await toolbar.getByRole('searchbox').boundingBox()];
    const filter = await toolbar.getByRole('combobox').first().boundingBox();
    const sameLine = Math.abs((search?.y ?? 0) - (filter?.y ?? 0)) < 2;
    expect.soft(sameLine || Math.abs((search?.x ?? 0) - (bar?.x ?? 0)) < 2, `search of ${path}`).toBe(true);
  }
});

test('touch: a row menu alone takes no line of its own in a card', async ({ page }, info) => {
  test.skip(info.project.name === 'desktop');
  await prepare(page, false);
  await page.goto('/requests');
  const card = page.getByRole('listitem').filter({ has: page.getByRole('button', { name: /^Действия/ }) }).first();
  const [box, menu] = [await card.boundingBox(), await card.getByRole('button', { name: /^Действия/ }).boundingBox()];
  expect((menu?.y ?? 0) - (box?.y ?? 0), 'the menu stands at the top of the card').toBeLessThan(16);
});

test('a document number on the home screen is not broken', async ({ page }) => {
  await prepare(page, false);
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  const number = page.getByText(/^S-2026-\d+$/).first();
  await expect(number).toBeVisible();
  expect(await number.evaluate((node) => node.getClientRects().length), 'lines of the number').toBe(1);
});
