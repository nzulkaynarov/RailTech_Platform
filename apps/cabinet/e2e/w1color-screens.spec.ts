/**
 * FRONT-1.3 · снимки Cabinet «до» (origin/main) и «после» (ветка) на данных, где видны статусы класса «цвет только у
 * отклонения»: КП «Отклонено», акт «Возвращён», плашки «ждут решения», заказ и запрос цены партнёра, «На проверке».
 * Префикс файла — W1COLOR_WHEN (before | after), папка — E2E_SCREENS_DIR:
 *   W1COLOR_WHEN=after E2E_SCREENS_DIR=../../../../docs/screens/w1color E2E_SCREENS_SPEC=w1color-screens \
 *     ../../scripts/heavy-lock.sh playwright test -c playwright.screens.config.ts
 * «До» — то же на чистом checkout origin/main с этим спеком (W1COLOR_WHEN=before).
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const WHEN = process.env.W1COLOR_WHEN ?? 'after';
const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;
const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');
const PARTNER = { roles: ['partner'], modules: ['my_products', 'catalog_requests', 'letters', 'messages', 'profile'] };

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(FIXTURE_NOW);
});

async function signIn(page: Page, role: 'actor' | 'viewer', access?: { roles: string[]; modules: string[] }) {
  await page.addInitScript(
    ([session]) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', 'ru');
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    [JSON.stringify({ role, auth_method: 'magic_link', dataset: 'demo', ...(access ? { access } : {}) })] as const,
  );
}

const shot = (page: Page, name: string) => snap(page, `${WHEN}-cabinet-${name}`, { axe: false, widths: SIZES });

test('клиент: КП «Отклонено» (все версии) и акты «Возвращён»', async ({ page }) => {
  await signIn(page, 'actor');
  await page.goto('/quotes');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await shot(page, 'client-quotes');
  await page.goto('/acts');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByText('Возвращён', { exact: false }).first()).toBeVisible();
  await shot(page, 'client-acts');
  await page.goto('/contracts');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await shot(page, 'client-contracts');
});

test('клиент: смена реквизитов «На проверке» в компании', async ({ page }) => {
  await signIn(page, 'actor');
  await page.goto('/company');
  await page.getByRole('button', { name: 'Изменить' }).click();
  await page.getByLabel('Расчётный счёт').fill('20208000555566667777');
  await page.getByLabel('МФО').fill('00014');
  await page.getByRole('button', { name: 'Сохранить' }).click();
  await expect(page.getByRole('status', { name: 'Запрос на смену банковских реквизитов' }).getByText('На проверке')).toBeVisible();
  await shot(page, 'client-company-bank-review');
});

test('наблюдатель: плашка «ждут решения» и КП', async ({ page }) => {
  await signIn(page, 'viewer');
  await page.goto('/quotes');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByText('ждут вашего решения', { exact: false }).first()).toBeVisible();
  await shot(page, 'viewer-quotes');
});

test('партнёр: заказы, запросы цены, «На проверке» у товара', async ({ page }) => {
  await signIn(page, 'actor', PARTNER);
  await page.goto('/partner/orders');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await shot(page, 'partner-orders');
  await page.goto('/my-products');
  await expect(page.getByRole('heading', { level: 1, name: 'Мои товары' })).toBeVisible();
  await expect(page.getByText('На проверке', { exact: false }).first()).toBeVisible();
  await shot(page, 'partner-products');
  await page.goto('/my-products?card=9001');
  await expect(page.getByTestId('doc-status-pending')).toBeVisible();
  await shot(page, 'partner-product-card-document-review');
});
