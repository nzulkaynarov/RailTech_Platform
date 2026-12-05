/**
 * MAIL-SIG-1: шапка Кабинета показывает название оператора из GET /operator (SystemSetting.platform_name), а не слово из кода.
 * Dev-сборка с моком портального API (MSW), оператор «Ромашка»: `E2E_SCREENS_SPEC=mailsig1-brand` на конфиге
 * playwright.screens.config.ts. Снимки 1440 и 390 px и axe — в docs/screens/mailsig1 (E2E_SCREENS_DIR).
 */
import { expect, test } from '@playwright/test';
import { snap } from './helpers/shots';

for (const size of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
] as const) {
  test(`шапка Кабинета: название оператора «Ромашка», ${String(size.width)}`, async ({ page }) => {
    await page.setViewportSize(size);
    await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
    await page.addInitScript(() => {
      window.localStorage.setItem('cabinet.mock.operator', 'Ромашка');
      window.localStorage.setItem('cabinet.language', 'ru');
    });
    await page.goto('/login');
    await expect(page.locator('header').getByText('Кабинет Ромашка', { exact: true })).toBeVisible();
    await expect(page.locator('header').getByText('RT', { exact: true })).toHaveCount(0);
    await expect(page).toHaveTitle('Вход в кабинет · Кабинет Ромашка');
    await snap(page, 'cabinet-header-brand', { widths: [size] });
  });
}
