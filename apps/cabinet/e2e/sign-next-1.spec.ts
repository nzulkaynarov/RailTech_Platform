/**
 * SIGN-NEXT-1: a contract whose remarks are with us does not wait for the client, and «Ваш менеджер» is one person on the
 * home page and in the contract row. Dev build with the mock of the portal API (MSW):
 * `E2E_SCREENS_SPEC=sign-next-1` with playwright.screens.config.ts. Screenshots and axe go to docs/screens/sign-next-1.
 */
import { expect, test } from '@playwright/test';
import { snap } from './helpers/shots';

const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');
const SIZES = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
] as const;

for (const size of SIZES) {
  test(`договоры: замечания у нас и ваш менеджер, ${String(size.width)}`, async ({ page }) => {
    await page.setViewportSize(size);
    await page.clock.setFixedTime(FIXTURE_NOW);
    await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
    await page.addInitScript(
      ([session, lang]) => {
        window.sessionStorage.setItem('cabinet.mock.session', session);
        window.localStorage.setItem('cabinet.language', lang);
      },
      [JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }), 'ru'] as const,
    );
    await page.goto('/contracts');
    await page.getByRole('button', { name: 'Есть замечания к договору D-2026-0048' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Что изменить').fill('Уточните срок поставки');
    await dialog.getByRole('button', { name: 'Отправить замечания' }).click();
    await expect(page.getByText('Замечания у нас', { exact: true })).toBeVisible();
    await expect(page.getByText('1 договор ждёт вашего согласования', { exact: true })).toBeVisible();

    await page.getByRole('button', { name: 'Принять редакцию договора D-2026-0029' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Принять редакцию' }).click();
    await expect(page.getByText(/передайте его вашему менеджеру \(Дилноза Каримова\)/)).toBeVisible();
    await expect(page.getByText(/договор ждёт вашего согласования/)).toHaveCount(0);
    await snap(page, 'cabinet-contracts', { widths: [size] });

    await page.getByRole('link', { name: 'Главная', exact: true }).first().click();
    await expect(page.getByText('Дилноза Каримова', { exact: true })).toBeVisible();
    await expect(page.getByText(/D-2026-0048/)).toBeVisible();
    await snap(page, 'cabinet-home', { widths: [size] });
  });
}
