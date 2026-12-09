/**
 * LOGIN-TRUTH на dev-сборке с моком портального API: страница входа /login в RU и UZ (строка UZ самая длинная).
 * Снимки 1440 и 390 px, axe (serious/critical = 0), прокрутки нет. Запуск из apps/cabinet:
 *   E2E_SCREENS_DIR=../../../../docs/screens/login-truth E2E_SCREENS_SPEC=login-truth npx playwright test -c playwright.screens.config.ts
 */
import { expect, test } from '@playwright/test';
import { snap } from './helpers/shots';

for (const [lang, title] of [
  ['ru', 'Вход в кабинет'],
  ['uz', 'Kabinetga kiriş'],
] as const) {
  test(`страница входа: подзаголовок целиком, без прокрутки (${lang})`, async ({ page }) => {
    await page.addInitScript((l) => window.localStorage.setItem('cabinet.language', l), lang);
    await page.goto('/login');
    await expect(page.getByRole('heading', { name: title })).toBeVisible();
    await snap(page, `login-${lang}`);
  });
}
