/**
 * ФРОНТ-1.6 «честный текст» в Кабинете на dev-сборке с моком портального API: код входа «передан» (отправлено — только по
 * подтверждению почты), нет обещаний «менеджер свяжется» и «мы сообщим». 1512 и 390 px, снимок, axe (serious/critical = 0),
 * нет горизонтальной прокрутки. Запуск из apps/cabinet:
 *   E2E_SCREENS_DIR=../../../../docs/screens/w1honest E2E_SCREENS_SPEC=front-w1-honest-text npx playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const WIDTHS = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

async function language(page: Page, lang: 'ru' | 'uz') {
  await page.addInitScript((value) => window.localStorage.setItem('cabinet.language', value), lang);
}

test('экран кода входа по ссылке: «Код передан на …», не «Отправили»', async ({ page }) => {
  await language(page, 'ru');
  await page.goto('/d/live-token-0123456789');
  await page.getByRole('button', { name: 'Принять предложение' }).click();
  const dialog = page.getByRole('dialog', { name: 'Подтвердите, что это вы' });
  await expect(dialog.getByText(/Код передан на p\*\*\*@vostok-trans\.uz\. Он действует 10 минут\./)).toBeVisible();
  await expect(dialog.getByText(/Отправили код/)).toHaveCount(0);
  await snap(page, 'cabinet-code-dialog', { widths: WIDTHS });
});

test('код ушёл и в Telegram: «передан … и в Telegram»', async ({ page }) => {
  await language(page, 'ru');
  await page.goto('/d/tg-token-0123456789');
  await page.getByRole('button', { name: 'Принять предложение' }).click();
  const dialog = page.getByRole('dialog', { name: 'Подтвердите, что это вы' });
  await expect(dialog.getByText(/Код передан на p\*\*\*@vostok-trans\.uz и в Telegram/)).toBeVisible();
  await snap(page, 'cabinet-code-dialog-telegram', { widths: WIDTHS });
});

test('вход: новому клиенту — «Оставьте заявку», без «менеджер свяжется с вами»', async ({ page }) => {
  await language(page, 'ru');
  await page.goto('/login');
  await expect(page.getByText('Ещё не работали с нами? Оставьте заявку.', { exact: true })).toBeVisible();
  await expect(page.getByText(/свяжется/)).toHaveCount(0);
  await snap(page, 'cabinet-login-new-client', { widths: WIDTHS });
});
