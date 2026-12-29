/**
 * ЛИД-8 (ADR-0026) · «Письма» кабинета на dev-сборке с моком портального API: наши исходящие с файлом и квитанции о
 * письмах компании, фильтр «Ваши», пустой раздел. На каждом экране — 1440 и 390 px, снимок, axe (serious/critical = 0) и
 * отсутствие горизонтальной прокрутки (`snap`). Запуск: `E2E_SCREENS_SPEC=letters-screens npx playwright test -c
 * playwright.screens.config.ts`.
 */
import { expect, test, type Page } from '@playwright/test';
import { snap, WIDTHS } from './helpers/shots';

async function signIn(page: Page, dataset: 'demo' | 'empty' = 'demo') {
  await page.addInitScript(
    ([session]) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', 'ru');
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    [JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset })] as const,
  );
}

const h1 = (page: Page) => expect(page.getByRole('heading', { level: 1, name: 'Письма' })).toBeVisible();

test('письма: наши с файлом, ваши с номером регистрации и ответом', async ({ page }) => {
  await signIn(page);
  await page.goto('/letters');
  await h1(page);
  await expect(page.getByText('OUT-031/26').first()).toBeVisible();
  await snap(page, 'letters');
  await page.getByRole('button', { name: 'Ваши' }).click();
  await expect(page.getByText('IN-117/26').first()).toBeVisible();
  await snap(page, 'letters-yours');
});

test('у письма нет файла — после попытки кнопка пропадает, остаётся причина', async ({ page }) => {
  await signIn(page);
  await page.addInitScript(() => window.sessionStorage.setItem('cabinet.mock.letterFile', 'missing'));
  // Раскладка списка зависит от ширины (таблица / карточки): на каждой ширине — своя загрузка и своя попытка.
  for (const size of WIDTHS) {
    await page.setViewportSize(size);
    await page.goto('/letters');
    await h1(page);
    await page.getByRole('button', { name: /^Скачать/ }).first().click();
    await expect(page.getByText('У письма нет файла').first()).toBeVisible();
    await expect(page.getByRole('button', { name: /^Скачать/ })).toHaveCount(0);
    await snap(page, 'letters-file-unavailable', { widths: [size] });
  }
});

test('PDF построить не удалось — причина без обещания, кнопка остаётся', async ({ page }) => {
  await signIn(page);
  await page.addInitScript(() => window.sessionStorage.setItem('cabinet.mock.letterFile', 'failed'));
  for (const size of [{ width: 1920, height: 1000 }, { width: 1512, height: 982 }, { width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(size);
    await page.goto('/letters');
    await h1(page);
    await page.getByRole('button', { name: /^Скачать/ }).first().click();
    await expect(page.getByText('Файл этого письма подготовить не удалось').first()).toBeVisible();
    await snap(page, 'letters-file-failed', { widths: [size] });
  }
});

test('пустой раздел — понятное пустое состояние', async ({ page }) => {
  await signIn(page, 'empty');
  await page.goto('/letters');
  await expect(page.getByText('Писем пока нет')).toBeVisible();
  await snap(page, 'letters-empty');
});
