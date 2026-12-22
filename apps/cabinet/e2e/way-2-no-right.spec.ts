/**
 * WAY-2 · Кабинет: действия контакта без права остаются видимыми и недоступными, нажатие называет коллегу (мок MSW, без стенда):
 * `E2E_SCREENS_DIR=../../../../docs/screens/way-2 E2E_SCREENS_SPEC=way-2-no-right ../../scripts/heavy-lock.sh playwright test -c playwright.screens.config.ts`.
 * Снимки 1440 и 390 px и axe — в docs/screens/way-2; данные — вымышленные фикстуры мока.
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');

async function signInViewer(page: Page) {
  await page.clock.setFixedTime(FIXTURE_NOW);
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript(
    ([session]) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', 'ru');
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    [JSON.stringify({ role: 'viewer', auth_method: 'magic_link', dataset: 'demo' })] as const,
  );
}

async function openReason(page: Page, name: string | RegExp) {
  const button = page.getByRole('button', { name }).first();
  await expect(button).toHaveAttribute('aria-disabled', 'true');
  await button.click();
  const reason = page.getByTestId('no-right');
  await expect(reason).toContainText('Может: Алишер Каримов, Нигора Рахимова.');
}

test('КП: принять и отклонить видны, причина называет коллег', async ({ page }) => {
  await signInViewer(page);
  await page.goto('/quotes/301');
  await expect(page.getByRole('heading', { level: 1, name: /KP-2026-0042/ })).toBeVisible();
  await openReason(page, 'Принять');
  await snap(page, 'quote-viewer');
});

test('договор: принять редакцию', async ({ page }) => {
  await signInViewer(page);
  await page.goto('/contracts');
  await expect(page.getByRole('heading', { level: 1, name: 'Договоры' })).toBeVisible();
  await openReason(page, /Принять редакцию договора/);
  await snap(page, 'contract-viewer');
});

test('счёт: «Я оплатил»', async ({ page }) => {
  await signInViewer(page);
  await page.goto('/invoices');
  await expect(page.getByRole('heading', { level: 1, name: 'Счета' })).toBeVisible();
  await openReason(page, /Я оплатил/);
  await snap(page, 'invoice-viewer');
});

test('акт: принять', async ({ page }) => {
  await signInViewer(page);
  await page.goto('/acts');
  await expect(page.getByRole('heading', { level: 1, name: 'Акты' })).toBeVisible();
  await openReason(page, /Принять акт/);
  await snap(page, 'act-viewer');
});

test('поставка: принять позицию', async ({ page }) => {
  await signInViewer(page);
  await page.goto('/deliveries');
  await expect(page.getByRole('heading', { level: 1, name: 'Поставки' })).toBeVisible();
  await openReason(page, /Принять позицию/);
  await snap(page, 'delivery-viewer');
});

test('сообщения: вместо выключенного поля — причина и коллеги', async ({ page }) => {
  await signInViewer(page);
  await page.goto('/messages');
  await expect(page.getByRole('heading', { level: 1, name: 'Сообщения' })).toBeVisible();
  await expect(page.getByRole('textbox')).toHaveCount(0);
  await snap(page, 'messages-viewer');
});
