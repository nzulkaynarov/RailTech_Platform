/**
 * CAB-LAYOUT-1 · every screen of the Cabinet on the portal mock at 1512, 820 (touch) and 390 (touch): the shared layout
 * rules and axe. `npm run test:e2e:layout`.
 */
import { expect, test, type Page } from '@playwright/test';

import { checkScreen } from './support/layout';

/** «Today» of the mock fixtures, as in vitest. */
const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');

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

async function prepare(page: Page, guest: boolean) {
  await page.clock.setFixedTime(FIXTURE_NOW);
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript(
    (session) => {
      if (session) window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', 'ru');
    },
    guest ? '' : JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }),
  );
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
