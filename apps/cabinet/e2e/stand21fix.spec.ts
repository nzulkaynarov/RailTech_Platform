/**
 * STAND21-FIX H5 · отменённый счёт в списке «Счета»: нет «Остатка» и «Оплатить до», слово статуса одно. Dev-сборка с моком (MSW):
 *   E2E_SCREENS_DIR=../../../../docs/screens/stand21fix E2E_SCREENS_SPEC=stand21fix E2E_SCREENS_PORT=<свободный> \
 *   npx playwright test -c playwright.screens.config.ts
 */
import { expect, test } from '@playwright/test';
import { snap } from './helpers/shots';

const WIDTHS = [
  { width: 1512, height: 900 },
  { width: 390, height: 844 },
] as const;

test('отменённый счёт: статус «Отменён», без остатка и срока оплаты', async ({ page }) => {
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript((session) => {
    window.sessionStorage.setItem('cabinet.mock.session', session);
    window.localStorage.setItem('cabinet.language', 'ru');
    window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
  }, JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo', access: { roles: ['client'], modules: ['invoices', 'documents'] } }));
  await page.goto('/invoices');
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(page.getByText('S-2026-0088').first()).toBeVisible();
  await snap(page, 'cabinet-invoices-cancelled', { widths: WIDTHS });
});
