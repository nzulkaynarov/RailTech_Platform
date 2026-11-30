/**
 * ФРОНТ-1.4 · Кабинет: пустое значение в списках — «—», а не «Ещё нет» / «Ещё без проекта» / «Нет» (стандарт интерфейса §17.8).
 * Dev-сборка с моком портального API: `E2E_SCREENS_SPEC=w1-empty-cabinet` на конфиге playwright.screens.config.ts.
 * Снимки 1512 и 390 px и axe — в docs/screens/w1empty (E2E_SCREENS_DIR).
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');
const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

async function signIn(page: Page) {
  await page.clock.setFixedTime(FIXTURE_NOW);
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript(
    ([session, lang]) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', lang);
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    [JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo' }), 'ru'] as const,
  );
}

for (const size of SIZES) {
  test(`списки без «Ещё нет» и «Ещё без проекта», ${String(size.width)}`, async ({ page }) => {
    await page.setViewportSize(size);
    await signIn(page);
    await page.goto('/contracts');
    await expect(page.getByRole('heading', { level: 1, name: 'Договоры' })).toBeVisible();
    await expect(page.getByText('Ещё нет')).toHaveCount(0);
    await snap(page, 'cabinet-contracts', { widths: [size] });

    await page.goto('/requests');
    await expect(page.getByRole('heading', { level: 1, name: 'Заявки' })).toBeVisible();
    await expect(page.getByText('Ещё без проекта')).toHaveCount(0);
    await snap(page, 'cabinet-requests', { widths: [size] });
  });
}
