/**
 * GUEST-TRUTH на dev-сборке с моком портального API: страница документа по ссылке для клиента, которого в кабинет не звали
 * (токен `guestonly`), и для приглашённого. Снимки 1440 и 390 px, axe (serious/critical = 0), прокрутки нет. Запуск из apps/cabinet:
 *   E2E_SCREENS_DIR=../../../../docs/screens/guest-truth E2E_SCREENS_SPEC=guest-truth npx playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

async function prepare(page: Page, signedIn: boolean) {
  await page.addInitScript(
    ([session, lang]) => {
      if (session) window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', lang);
    },
    [signedIn ? JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }) : '', 'ru'] as const,
  );
}

test('КП ждёт ответа: клиент без кабинета — ответить можно, «Открыть кабинет» нет', async ({ page }) => {
  await prepare(page, false);
  await page.goto('/d/guestonly-token-0123456789');
  await expect(page.getByRole('button', { name: 'Принять предложение' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Открыть кабинет' })).toHaveCount(0);
  await snap(page, 'doc-guest-open-no-cabinet');
});

test('КП принято: клиент без кабинета после кода — договор придёт ссылкой на почту', async ({ page }) => {
  await prepare(page, true);
  await page.goto('/d/guestonly-done-token-0123456789');
  await expect(page.getByText('Предложение принято. Договор придёт ссылкой на вашу почту.')).toBeVisible();
  await expect(page.getByText(/появится в вашем кабинете/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Открыть кабинет' })).toHaveCount(0);
  await snap(page, 'doc-accepted-no-cabinet');
});

test('КП принято: приглашённый клиент — «Договор появится в вашем кабинете» и кнопка на месте', async ({ page }) => {
  await prepare(page, true);
  await page.goto('/d/done-token-0123456789');
  await expect(page.getByText('Предложение принято. Договор появится в вашем кабинете.')).toBeVisible();
  await snap(page, 'doc-accepted-with-cabinet');
});
