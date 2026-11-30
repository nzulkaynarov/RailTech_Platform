/**
 * ФРОНТ-1.9 · ссылка открывает саму запись: из «Требует вашего решения» договор, счёт и акт открываются в своём разделе со строкой,
 * выделенной по `?focus=<id>`. Dev-сборка с моком портального API, 1512 и 390 px, снимок, axe и прокрутка (`snap`).
 * Запуск из apps/cabinet: E2E_SCREENS_DIR=../../../../docs/screens/w1links E2E_SCREENS_SPEC=w1links-cabinet ../../scripts/heavy-lock.sh playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');
const WIDTHS = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(FIXTURE_NOW);
  await page.addInitScript(
    ([session]) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', 'ru');
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    [JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' })] as const,
  );
});

const h1 = (page: Page, name: string) => expect(page.getByRole('heading', { level: 1, name })).toBeVisible();

const CASES = [
  { number: 'S-2026-0124', path: /\/invoices\?focus=\d+$/, title: 'Счета', shot: 'cabinet-invoice' },
  { number: 'D-2026-0048', path: /\/contracts\?focus=\d+$/, title: 'Договоры', shot: 'cabinet-contract' },
  { number: 'A-2026-0090', path: /\/acts\?focus=\d+$/, title: 'Акты', shot: 'cabinet-act' },
] as const;

for (const item of CASES) {
  test(`«Требует вашего решения» → ${item.number}: открыта строка этой записи`, async ({ page }) => {
    await page.goto('/requests');
    await h1(page, 'Заявки');
    const widget = page.getByRole('region', { name: 'Требует вашего решения' });
    await expect(widget.getByRole('link').first()).toBeVisible();
    const more = widget.getByRole('button', { name: /^Показать все/ });
    if (await more.count()) await more.first().click();
    await widget.getByRole('link', { name: item.number }).click();
    await expect(page).toHaveURL(item.path);
    await h1(page, item.title);
    const row = page.locator('[aria-current="true"]').first();
    await expect(row).toContainText(item.number);
    await expect(page.locator('[data-focused-row="true"]')).toHaveCount(1);
    await snap(page, item.shot, { widths: WIDTHS });
  });
}
