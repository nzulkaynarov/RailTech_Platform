/**
 * WAY-ACCEPT-2 · приёмка поставки на dev-сборке с моком (MSW): окно подтверждения и устаревшие окна, 1512, 1280 и 390 px, axe.
 * Запуск из apps/cabinet: `E2E_SCREENS_DIR=../../../../docs/screens/way-accept-2 E2E_SCREENS_SPEC=way-accept-2 npx playwright test -c playwright.screens.config.ts`.
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const LINE = 'Редуктор червячный NMRV 063';
const widths = [
  { width: 1512, height: 900 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
];

async function openDeliveries(page: Page) {
  await page.clock.setFixedTime(new Date('2026-10-14T12:00:00+05:00'));
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript(
    (session) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', 'ru');
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }),
  );
  await page.goto('/deliveries');
  await expect(page.getByRole('heading', { level: 1, name: 'Поставки' })).toBeVisible();
}

test('подтверждение приёмки', async ({ page }) => {
  await openDeliveries(page);
  await page.getByRole('button', { name: `Принять позицию ${LINE}` }).click();
  await expect(page.getByRole('dialog', { name: 'Принять позицию?' })).toBeVisible();
  await snap(page, 'accept-confirm', { widths });
});

for (const [name, opener, submit] of [
  ['accept-stale', 'Принять позицию', 'Принять'],
  ['claim-stale', 'Есть замечания по позиции', 'Отправить замечание'],
] as const) {
  test(`устаревшее окно: ${name}`, async ({ page }) => {
    await openDeliveries(page);
    await page.evaluate(() => window.sessionStorage.setItem('cabinet.mock.delivery-stale', '1'));
    await page.getByRole('button', { name: `${opener} ${LINE}` }).click();
    const dialog = page.getByRole('dialog');
    if (name === 'claim-stale') await dialog.getByLabel('Причина замечания').fill('Повреждена упаковка');
    await dialog.getByRole('button', { name: submit, exact: true }).click();
    await expect(dialog.getByText(/Кто записал: ваш коллега Демо Коллега/)).toBeVisible();
    await expect(dialog.getByRole('button', { name: submit, exact: true })).toHaveCount(0);
    await snap(page, name, { widths });
  });
}
