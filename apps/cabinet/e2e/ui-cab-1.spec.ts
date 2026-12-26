/**
 * UI-CAB-1 · layout of profile, invoices, the «I have paid» window and the home page of a client, a viewer and a partner at
 * 1512, 1280 and 390 px with long invented data: geometry checks, axe and screenshots. Dev build with the MSW mock, no stand.
 *   E2E_SCREENS_SPEC=ui-cab-1 E2E_SCREENS_DIR=../../../../docs/screens/ui-cab-1 npx playwright test -c playwright.screens.config.ts
 * `UICAB_PHASE=before` — screenshots only (run against the code before the change).
 */
import { expect, test, type Page } from '@playwright/test';
import path from 'node:path';

import { SCREENS_DIR } from './helpers/env';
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

/** Elements whose text does not fit: cut by `truncate` or `line-clamp`. */
const cut = (page: Page, selector: string) =>
  page.locator(selector).evaluateAll((nodes) =>
    nodes.filter((n) => n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 1).map((n) => n.textContent),
  );

test('profile: long values and many sessions stay inside the cards', async ({ page }) => {
  await open(page, 'client', '/profile');
  await expect(page.getByRole('heading', { name: 'Где выполнен вход' })).toBeVisible();
  await shot(page, 'client-profile');
  if (BEFORE) return;
  await expect(page.getByRole('list', { name: 'Где выполнен вход' }).getByRole('listitem')).toHaveCount(5);
  await page.getByRole('button', { name: 'Показать все (9)' }).click();
  await page.setViewportSize(WIDTHS[2]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

for (const who of ['client', 'viewer'] as const) {
  test(`invoices: ${who}`, async ({ page }) => {
    await open(page, who, '/invoices');
    await expect(page.getByText('S-2026-0118')).toBeVisible();
    await shot(page, `${who}-invoices`);
    if (BEFORE) return;
    for (const size of WIDTHS.slice(0, 2)) {
      await page.setViewportSize(size);
      await page.waitForTimeout(300);
      // every row keeps its actions on one line
      const lines = await page.locator('[data-slot="row-actions"]').evaluateAll((rows) =>
        rows.map((row) => new Set(Array.from(row.querySelectorAll('button')).map((b) => { const r = b.getBoundingClientRect(); return Math.round(r.top + r.height / 2); })).size),
      );
      expect(Math.max(...lines)).toBe(1);
      expect(await page.locator('[data-slot="table-container"]').evaluate((n) => n.scrollWidth - n.clientWidth)).toBeLessThanOrEqual(1);
      // the project link and the status pill are one line each, no sum or number is cut
      const heights = await page.locator('tbody a[href^="/deals/"], tbody [data-slot="clip"] > [data-slot="badge"]').evaluateAll((nodes) =>
        nodes.map((n) => ({ text: n.textContent, lines: n.getClientRects().length, height: Math.round(n.getBoundingClientRect().height) })),
      );
      expect(heights.length).toBeGreaterThan(5);
      expect(heights.filter((n) => n.lines !== 1 || n.height > 26)).toEqual([]);
      expect(await cut(page, 'tbody [data-slot="clip"]')).toEqual([]);
      // the text of every payment proof starts at the same x
      const left = await page.locator('[data-slot="proof-text"]').evaluateAll((nodes) => nodes.map((n) => Math.round(n.getBoundingClientRect().left)));
      expect(left.length).toBeGreaterThan(1);
      expect(new Set(left).size).toBe(1);
    }
  });
}

test('«I have paid»: fields line up, the buttons stay on screen', async ({ page }) => {
  await open(page, 'client', '/invoices');
  for (const size of WIDTHS) {
    await page.setViewportSize(size);
    await page.getByRole('button', { name: 'Я оплатил: счёт S-2026-0118' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await page.screenshot({ path: path.join(SCREENS_DIR, `client-pay-window-${size.width}.png`) });
    if (!BEFORE) {
      for (const name of ['Отмена', 'Отправить', 'Закрыть окно']) await expect(dialog.getByRole('button', { name })).toBeInViewport({ ratio: 1 });
      const close = (await dialog.getByRole('button', { name: 'Закрыть окно' }).boundingBox())!;
      expect(Math.min(close.width, close.height)).toBeGreaterThanOrEqual(24);
      if (size.width > 640) {
        const tops = await dialog.locator('input[inputmode]').evaluateAll((nodes) => nodes.map((n) => Math.round(n.getBoundingClientRect().top)));
        expect(tops[0]).toBe(tops[1]);
      }
      await snap(page, `client-pay-window-axe`, { widths: [size], screenshot: false });
    }
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
  }
});

for (const who of ['client', 'viewer', 'partner'] as const) {
  test(`home: ${who}`, async ({ page }) => {
    await open(page, who, '/');
    await expect(page.getByRole('heading', { name: 'В работе у нас' })).toBeVisible();
    await shot(page, `${who}-home`);
    if (BEFORE) return;
    await page.setViewportSize(WIDTHS[2]);
    expect(await cut(page, 'nav[aria-label] li span.truncate')).toEqual([]);
    for (const size of WIDTHS.slice(0, 2)) {
      await page.setViewportSize(size);
      await page.waitForTimeout(200);
      expect(await cut(page, 'section[aria-labelledby="home-work"] .line-clamp-3')).toEqual([]);
      // no line of an action runs under its button
      const under = await page.getByRole('list', { name: 'Что от вас нужно' }).getByRole('listitem').evaluateAll((rows) =>
        rows.filter((row) => {
          const button = row.querySelector('a[data-slot="button"]')!.getBoundingClientRect();
          return Array.from(row.querySelectorAll('p, span.inline-flex > span')).some((n) => {
            const r = n.getBoundingClientRect();
            return r.right > button.left + 1 && r.left < button.right && r.bottom > button.top && r.top < button.bottom;
          });
        }).length,
      );
      expect(under).toBe(0);
    }
  });
}
