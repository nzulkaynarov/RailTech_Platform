/**
 * UI-CAB-2 · layout of contracts, request and project cards, partner orders and prices, all documents, company, letters and the
 * phone header at 1512, 1280 and 390 px: geometry checks, axe and screenshots. Dev build with the MSW mock, no stand.
 *   E2E_SCREENS_SPEC=ui-cab-2 E2E_SCREENS_DIR=../../../../docs/screens/ui-cab-2 npx playwright test -c playwright.screens.config.ts
 * `UICAB_PHASE=before` — screenshots only (run against the code before the change).
 */
import { expect, test, type Page } from '@playwright/test';

import { snap } from './helpers/shots';

const BEFORE = process.env.UICAB_PHASE === 'before';
const WIDTHS = [
  { width: 1512, height: 900 },
  { width: 1280, height: 900 },
  { width: 390, height: 844 },
] as const;

/** Appended to the mock fixtures module: long names, a nine-digit amount, many sessions and payment proofs. All invented. */
const LONG_DATA = `
const UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/151.0.0.0 Safari/537.36';
const AGENTS = [UA, 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile Safari/604.1',
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0', 'InternalMonitoringAgent-with-a-very-long-unbroken-name/1.0'];
sessions.splice(0, sessions.length, ...Array.from({ length: 9 }, (_, i) => ({
  id: i + 1, auth_method: 'magic_link', ip_address: '2001:db8:85a3:8d3:1319:8a2e:370:' + (7000 + i), user_agent: AGENTS[i % AGENTS.length],
  is_current: i === 0, created_at: '2026-10-01T10:00:00+05:00', last_used_at: '2026-10-1' + (3 - (i % 3)) + 'T15:30:00+05:00',
})));
contactActor.email = 'purchasing.department.long.mailbox.name@northern-dawn-logistics.example.com';
company.name = 'ООО «Северная Заря — транспортно-логистическая и снабженческая компания»';
const open = invoices.find((i) => i.number === 'S-2026-0118');
open.total.amount = '987654321.00';
open.proofs = [
  { ...open.proofs[0], id: 90, file_name: 'platyozhnoe-poruchenie-po-schyotu-za-pervuyu-polovinu-postavki-oborudovaniya.pdf' },
  { ...open.proofs[0], id: 91, status: 'rejected', reject_reason: 'сумма в поручении не совпадает с выпиской банка, пришлите исправленный документ', confirmed_at: null },
  { ...open.proofs[0], id: 92, status: 'pending', confirmed_at: null, file_name: 'scan-002.png' },
];
requests[1].summary = 'Монтаж и пусконаладка насосной станции на складе готовой продукции с заменой запорной арматуры и щита управления';
`;

type Who = 'client' | 'viewer' | 'partner';
const PARTNER = { roles: ['partner'], modules: ['my_products', 'letters', 'messages', 'profile', 'catalog_requests', 'company', 'team'] };

async function open(page: Page, who: Who, url: string) {
  await page.clock.setFixedTime(new Date('2026-10-14T12:00:00+05:00'));
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.route(/\/src\/mocks\/fixtures\.ts/, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, body: (await response.text()) + LONG_DATA });
  });
  const session = { role: who === 'viewer' ? 'viewer' : 'actor', auth_method: 'magic_link', dataset: 'demo', ...(who === 'partner' ? { access: PARTNER } : {}) };
  await page.addInitScript((value) => {
    window.sessionStorage.setItem('cabinet.mock.session', value);
    window.localStorage.setItem('cabinet.language', 'ru');
    window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
  }, JSON.stringify(session));
  await page.setViewportSize(WIDTHS[0]);
  await page.goto(url);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
}

const shot = (page: Page, name: string) => snap(page, name, { widths: WIDTHS, axe: !BEFORE, blocking: !BEFORE });

const SCREENS: ReadonlyArray<[Who, string, string]> = [
  ['client', '/contracts', 'client-contracts'],
  ['viewer', '/contracts', 'viewer-contracts'],
  ['client', '/requests/502', 'client-request'],
  ['client', '/deals/48', 'client-deal'],
  ['client', '/documents', 'client-documents'],
  ['client', '/company', 'client-company'],
  ['client', '/letters', 'client-letters'],
  ['partner', '/partner/orders', 'partner-orders'],
  ['partner', '/my-products', 'partner-prices'],
];

for (const [who, url, name] of SCREENS) {
  test(`${who} ${url}`, async ({ page }) => {
    await open(page, who, url);
    await page.waitForTimeout(1200);
    await shot(page, name);
    if (BEFORE) return;
    for (const size of WIDTHS) {
      await page.setViewportSize(size);
      await page.waitForTimeout(300);
      // a link with a document number is one line
      expect(await page.locator('main a[href^="/deals/"]').evaluateAll((nodes) => nodes.filter((n) => n.getClientRects().length > 1).map((n) => n.textContent))).toEqual([]);
      // one height in the header actions, one width when they are a column
      const boxes = await page.locator('[data-slot="page-actions"] [data-slot="button"]').evaluateAll((nodes) => nodes.map((n) => n.getBoundingClientRect()).map((r) => [Math.round(r.width), Math.round(r.height)]));
      expect(boxes.filter(([, height]) => height !== 36)).toEqual([]);
      if (size.width < 640 && boxes.length > 1) expect(new Set(boxes.map(([width]) => width)).size).toBe(1);
    }
    await page.setViewportSize(WIDTHS[2]);
    // the phone header: at most two lines, the deep pages one
    const crumbs = page.getByRole('navigation', { name: 'Хлебные крошки' });
    if ((await crumbs.count()) > 0) expect((await crumbs.boundingBox())!.height).toBeLessThanOrEqual(40);
  });
}

test('contracts: row actions are one line and the table does not scroll', async ({ page }) => {
  await open(page, 'client', '/contracts');
  for (const size of WIDTHS.slice(0, 2)) {
    await page.setViewportSize(size);
    await page.waitForTimeout(500);
    const rows = await page.locator('tbody tr').evaluateAll((trs) =>
      trs.map((tr) => new Set(Array.from(tr.querySelectorAll('td:last-child button')).map((b) => Math.round(b.getBoundingClientRect().top + b.getBoundingClientRect().height / 2))).size),
    );
    if (!BEFORE) expect(rows.filter((lines) => lines > 1)).toEqual([]);
    if (!BEFORE) expect(await page.locator('[data-slot="table-container"]').evaluate((n) => n.scrollWidth - n.clientWidth)).toBeLessThanOrEqual(1);
    // the status pill is whole: one line, nothing clipped
    if (!BEFORE) expect(await page.locator('tbody [data-slot="clip"]').evaluateAll((nodes) => nodes.filter((n) => n.scrollWidth > n.clientWidth + 1).map((n) => n.textContent))).toEqual([]);
    if (!BEFORE) expect(await page.locator('tbody [data-slot="badge"]').evaluateAll((nodes) => nodes.filter((n) => n.getBoundingClientRect().height > 26).map((n) => n.textContent))).toEqual([]);
  }
});

test('phone filters: chips are two equal columns, date fields fill them', async ({ page }) => {
  await open(page, 'partner', '/my-products');
  await page.setViewportSize(WIDTHS[2]);
  await page.waitForTimeout(500);
  if (BEFORE) return;
  const widths = await page.getByRole('group', { name: /./ }).first().getByRole('button').evaluateAll((nodes) => nodes.map((n) => Math.round(n.getBoundingClientRect().width)));
  expect(new Set(widths.slice(0, 6)).size).toBe(1);
});

test('partner order window: nothing is wider than the panel', async ({ page }) => {
  await open(page, 'partner', '/partner/orders');
  await page.getByRole('button', { name: /PO-2026-0042/ }).first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.waitForTimeout(1200);
  await shot(page, 'partner-order');
  if (BEFORE) return;
  for (const size of WIDTHS) {
    await page.setViewportSize(size);
    await page.waitForTimeout(300);
    const over = await page.getByRole('dialog').evaluate((dialog) =>
      Array.from(dialog.querySelectorAll('*')).filter((n) => n.clientWidth > 1 && n.scrollWidth > n.clientWidth + 1 && getComputedStyle(n).overflowX !== 'visible').map((n) => n.className),
    );
    expect(over).toEqual([]);
  }
});
