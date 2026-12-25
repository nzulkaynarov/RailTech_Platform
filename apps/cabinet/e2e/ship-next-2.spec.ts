/**
 * SHIP-NEXT-2: «Поставки» клиента при частичной отгрузке — сколько ушло и каждая накладная с перевозчиком. Dev-сборка с моком
 * портального API (MSW): `E2E_SCREENS_SPEC=ship-next-2` на конфиге playwright.screens.config.ts. Снимки 1440, 1920 и 390 px и axe —
 * в docs/screens/ship-next-2 (E2E_SCREENS_DIR).
 */
import { expect, test } from '@playwright/test';
import { snap } from './helpers/shots';

const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');
const SIZES = [
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
  { width: 390, height: 844 },
] as const;

for (const size of SIZES) {
  test(`поставки: частичная отгрузка, ${String(size.width)}`, async ({ page }) => {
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
    await page.goto('/deliveries');
    await expect(page.getByText('Отгружено 3 шт из 4 шт')).toBeVisible();
    await expect(page.getByText('UZP-77816002')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await snap(page, 'cabinet-deliveries-partial', { widths: [size] });
  });
}
