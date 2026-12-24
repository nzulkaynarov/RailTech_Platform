/**
 * OUT-C2 · договор после согласия клиента на dev-сборке с моком портального API: под статусом — чья подпись осталась (по факту
 * нашей подписи), без обещания «выставить на подписание». Снимки 1440 и 390 px, axe. Запуск из apps/cabinet:
 *   E2E_SCREENS_DIR=../../../../docs/screens/out-c2 E2E_SCREENS_SPEC=out-c2-contract-next npx playwright test -c playwright.screens.config.ts
 */
import { expect, test } from '@playwright/test';
import { snap } from './helpers/shots';

test('договор: с нашей стороны подписан — осталась подпись клиента', async ({ page }) => {
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript(() => {
    window.sessionStorage.setItem('cabinet.mock.session', JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }));
    window.localStorage.setItem('cabinet.language', 'ru');
    window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
  });
  await page.goto('/contracts');
  await page.getByRole('button', { name: 'Принять редакцию договора D-2026-0029' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Принять редакцию' }).click();
  await expect(page.getByText('С нашей стороны договор подписан. Осталась подпись вашей стороны.').first()).toBeVisible();
  await expect(page.getByText(/выставлен на подписание/)).toHaveCount(0);
  await snap(page, 'cabinet-contract-signed-by-us');
});
