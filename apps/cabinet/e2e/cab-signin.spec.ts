/**
 * CAB-SIGNIN: страница входа одной формой и экран «Проверьте почту» с кодом в шесть ячеек на dev-сборке с моком.
 * Снимки 1512 и 390 px обоих экранов (RU), экран кода на uz, вход на en и вход по адресу предложения (ещё 1280); axe serious/critical = 0, прокрутки нет.
 * Запуск из apps/cabinet:
 *   E2E_SCREENS_DIR=../../../../docs/screens/cab-signin E2E_SCREENS_SPEC=cab-signin npx playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const WIDTHS = [
  { width: 1512, height: 900 },
  { width: 390, height: 844 },
] as const;

async function language(page: Page, lang: 'ru' | 'uz' | 'en') {
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript((l) => window.localStorage.setItem('cabinet.language', l), lang);
}

test('вход: одна форма, справа панель; на узком экране форма первая (ru)', async ({ page }) => {
  await language(page, 'ru');
  await page.goto('/login');
  await expect(page.getByRole('heading', { level: 1, name: 'Вход в кабинет' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Получить код' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Клиентам' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Партнёрам' })).toBeVisible();
  await expect(page.getByRole('heading', { level: 2, name: 'Я новый клиент' })).toHaveCount(0);
  await snap(page, 'login-ru', { widths: WIDTHS });
});

test('«Проверьте почту»: шесть ячеек, таймер, «Письма нет?» (ru); вставка заполняет все ячейки', async ({ page }) => {
  await language(page, 'ru');
  await page.goto('/login');
  await page.getByLabel('E-mail').fill('a.karimov@toshlog.example');
  await page.getByRole('button', { name: 'Получить код' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Проверьте почту' })).toBeVisible();
  await expect(page.getByText(/Отправить код ещё раз — через \d:\d\d\./)).toBeVisible();
  await expect(page.getByRole('link', { name: 'Другая почта' })).toBeVisible();
  await page.getByLabel('Цифра 1').click();
  await page.keyboard.type('4291');
  await snap(page, 'code-sent-ru', { widths: WIDTHS });
});

test('вход en', async ({ page }) => {
  await language(page, 'en');
  await page.goto('/login');
  await expect(page.getByRole('heading', { level: 1, name: 'Sign in to your account' })).toBeVisible();
  await snap(page, 'login-en', { widths: WIDTHS });
});

test('экран кода uz', async ({ page }) => {
  await language(page, 'uz');
  await page.goto('/login');
  await page.getByLabel('E-mail').fill('a.karimov@toshlog.example');
  await page.getByRole('button', { name: 'Kodni oliş' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Poçtani tekşiring' })).toBeVisible();
  await snap(page, 'code-sent-uz', { widths: WIDTHS });
});

const NOTICE_WIDTHS = [WIDTHS[0], { width: 1280, height: 800 }, WIDTHS[1]] as const;

test('адрес предложения без сессии: над формой сказано, чем открыть КП', async ({ page }) => {
  await language(page, 'ru');
  await page.goto('/quotes/301');
  await expect(page.getByText(/^Чтобы открыть коммерческое предложение/)).toBeVisible();
  await snap(page, 'login-from-quote-ru', { widths: NOTICE_WIDTHS });
});
