/**
 * CLIENT-TRUTH · F4 и F5 на dev-сборке с моком портального API: строка статуса принятого КП (гость и вошедший контакт)
 * и блок «Первые шаги» (все шаги уже выполнены — блока нет; личный шаг Telegram не выполнен — блок есть).
 * Снимки 1440 и 390 px, axe (serious/critical = 0), прокрутки нет. Запуск из apps/cabinet:
 *   E2E_SCREENS_DIR=../../../../docs/screens/client-truth E2E_SCREENS_SPEC=client-truth npx playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

async function prepare(page: Page, signedIn: boolean) {
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript(
    ([session, lang]) => {
      if (session) window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', lang);
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    [signedIn ? JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }) : '', 'ru'] as const,
  );
}

test('F4: принятое КП — гость, кабинета не обещаем', async ({ page }) => {
  await prepare(page, false);
  await page.goto('/d/guestonly-done-token-0123456789');
  await expect(page.getByText('Предложение принято. Договор придёт ссылкой на вашу почту.')).toBeVisible();
  await expect(page.getByText(/появится в вашем кабинете/)).toHaveCount(0);
  await snap(page, 'doc-accepted-guest');
});

test('F4: принятое КП — вошедший контакт, договор в кабинете', async ({ page }) => {
  await prepare(page, true);
  await page.goto('/d/done-token-0123456789');
  await expect(page.getByText('Предложение принято. Договор появится в вашем кабинете.')).toBeVisible();
  await snap(page, 'doc-accepted-signed-in');
});

test('F5: личный шаг Telegram не выполнен — «Первые шаги» показаны', async ({ page }) => {
  await prepare(page, true);
  await page.goto('/requests');
  await expect(page.getByRole('heading', { level: 1, name: 'Заявки' })).toBeVisible();
  await expect(page.getByText('Первые шаги в кабинете')).toBeVisible();
  await snap(page, 'steps-telegram-pending');
});

test('F5: всё выполнено к первому показу — блока «Первые шаги» нет', async ({ page }) => {
  await prepare(page, true);
  // Telegram привязываем через профиль (мок привязывает после трёх опросов) и возвращаемся на главную без перезагрузки:
  // чек-лист монтируется заново, когда все четыре шага уже выполнены.
  await page.goto('/profile');
  await page.getByRole('button', { name: 'Подключить Telegram' }).click();
  await expect(page.getByText(/Telegram подключён/).first()).toBeVisible({ timeout: 20_000 });
  await page.getByRole('link', { name: 'Главная' }).first().click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Что от вас нужно' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'Что от вас нужно' })).toBeVisible();
  await page.waitForTimeout(1500); // данные чек-листа пришли — блок так и не появился
  await expect(page.getByText('Первые шаги в кабинете')).toHaveCount(0);
  await snap(page, 'steps-all-done-no-block');
});
