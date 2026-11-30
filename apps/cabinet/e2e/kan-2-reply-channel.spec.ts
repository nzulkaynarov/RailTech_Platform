/**
 * КАН-2 · форма «Я новый клиент»: e-mail обязателен, «Куда прислать ответ», экран «Спасибо» без лишних кнопок.
 * Dev-сборка с моком портального API и формы CRM (MSW), без стенда: `npm run test:e2e:kan2`.
 * Снимки 1512 и 390 px и axe — в docs/screens/kan2 (E2E_SCREENS_DIR): пустая форма, заполненная форма с выбранным Telegram, ошибка у поля «E-mail»,
 * успех для почты (только текст), успех для Telegram (одна кнопка «Открыть Telegram»), Telegram без ссылки (только текст).
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const WIDTHS = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

async function fillForm(page: Page, options: { email?: string; text?: string; telegram?: boolean } = {}) {
  await page.getByLabel('Как к вам обращаться').fill('Алишер');
  await page.getByLabel('Компания (необязательно)').fill('ООО Профиль Демо');
  if (options.email) await page.getByLabel('E-mail').fill(options.email);
  await page.getByLabel('Телефон').fill('+998 90 123 45 67');
  await page.getByLabel('Что нужно').fill(options.text ?? 'Нужен расчёт поставки, 50 тонн');
  if (options.telegram) await page.getByRole('radio', { name: 'В Telegram' }).check();
  await page.getByRole('checkbox', { name: /Даю согласие/ }).check();
}

async function openForm(page: Page) {
  await page.goto('/new-client');
  await expect(page.getByRole('button', { name: 'Отправить заявку' })).toBeEnabled();
}

test.describe('КАН-2: форма и ответ', () => {
  test('пустая форма: два сегмента в одном ряду, под формой нет второй кнопки Telegram', async ({ page }) => {
    await openForm(page);
    await expect(page.getByRole('link', { name: 'Написать в Telegram' })).toHaveCount(0);
    for (const size of WIDTHS) {
      await page.setViewportSize(size);
      const email = await page.getByRole('radio', { name: 'На почту' }).boundingBox();
      const telegram = await page.getByRole('radio', { name: 'В Telegram' }).boundingBox();
      expect(Math.abs((email?.y ?? 0) - (telegram?.y ?? 99))).toBeLessThan(4);
    }
    await snap(page, 'form-empty', { widths: WIDTHS });
  });

  test('заполненная форма, выбран Telegram: сегмент «В Telegram» выделен', async ({ page }) => {
    await openForm(page);
    await fillForm(page, { email: 'alisher@example.com', telegram: true });
    await expect(page.getByRole('radio', { name: 'В Telegram' })).toBeChecked();
    await snap(page, 'form-telegram', { widths: WIDTHS });
  });

  test('e-mail не указан: ошибка стоит у поля «E-mail»', async ({ page }) => {
    await openForm(page);
    await fillForm(page);
    await page.getByRole('button', { name: 'Отправить заявку' }).click();
    const email = page.getByLabel('E-mail');
    await expect(email).toBeFocused();
    await expect(email).toHaveAttribute('aria-invalid', 'true');
    const message = page.getByText('Укажите e-mail.');
    await expect(message).toBeVisible();
    const fieldBox = await email.boundingBox();
    const messageBox = await message.boundingBox();
    expect((messageBox?.y ?? 0) - ((fieldBox?.y ?? 0) + (fieldBox?.height ?? 0))).toBeLessThan(24);
    await snap(page, 'form-email-error', { widths: WIDTHS });
  });

  test('ответ на почту: «Спасибо», номер и текст, кнопок нет', async ({ page }) => {
    await openForm(page);
    await fillForm(page, { email: 'alisher@example.com' });
    await page.getByRole('button', { name: 'Отправить заявку' }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Спасибо! Заявка отправлена' })).toBeVisible();
    await expect(page.getByText('Ответим на alisher@example.com.')).toBeVisible();
    await expect(page.locator('main a[href*="t.me"], main button')).toHaveCount(0);
    await snap(page, 'sent-email', { widths: WIDTHS });
  });

  test('ответ в Telegram: одна кнопка «Открыть Telegram»', async ({ page }) => {
    await openForm(page);
    await fillForm(page, { email: 'alisher@example.com', telegram: true });
    await page.getByRole('button', { name: 'Отправить заявку' }).click();
    await expect(page.getByRole('link', { name: 'Открыть Telegram' })).toBeVisible();
    await expect(page.getByRole('link', { name: /Telegram/ })).toHaveCount(1);
    await snap(page, 'sent-telegram', { widths: WIDTHS });
  });

  test('Telegram, но ссылки от сервера нет: только текст, без кнопки', async ({ page }) => {
    await openForm(page);
    await fillForm(page, { email: 'alisher@example.com', telegram: true, text: 'Нужна интеграция #nolink' });
    await page.getByRole('button', { name: 'Отправить заявку' }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Спасибо! Заявка отправлена' })).toBeVisible();
    await expect(page.getByRole('link', { name: /Telegram/ })).toHaveCount(0);
    await snap(page, 'sent-telegram-nolink', { widths: WIDTHS });
  });
});
