/**
 * КАБ-ДЕЙСТВИЯ · действия в списках Кабинета всегда видны целиком (ui-standard §16.3): на каждой ширине каждая кнопка
 * в колонке «Действия» целиком лежит в видимой части таблицы — не обрезана и не уехала за край прокрутки.
 * Запуск из apps/cabinet: E2E_SCREENS_DIR=../../../../docs/screens/cabact E2E_SCREENS_SPEC=cabact-row-actions \
 *   npx playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');
const DUAL = {
  roles: ['client', 'partner'],
  modules: ['catalog_requests', 'quotes', 'documents', 'contracts', 'invoices', 'acts', 'deliveries', 'messages', 'company', 'team', 'profile', 'my_products', 'letters'],
};
const DESKTOP_WIDTHS = [1024, 1280, 1512] as const;
const LISTS: Array<[string, string]> = [
  ['contracts', '/contracts'],
  ['invoices', '/invoices'],
  ['acts', '/acts'],
  ['documents', '/documents'],
  ['partner-orders', '/partner/orders'],
];

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(FIXTURE_NOW);
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript((session) => {
    window.sessionStorage.setItem('cabinet.mock.session', session);
    window.localStorage.setItem('cabinet.language', 'ru');
    window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
  }, JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo', access: DUAL }));
});

/** Кнопки действий, чей прямоугольник выходит за видимую часть таблицы (контейнера прокрутки). */
async function clippedActions(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const bad: string[] = [];
    document.querySelectorAll('[data-slot="row-actions"]').forEach((box) => {
      const container = box.closest('[data-slot="table-container"]');
      if (!container) return;
      const area = container.getBoundingClientRect();
      box.querySelectorAll('button, a').forEach((el) => {
        const r = el.getBoundingClientRect();
        if (r.width === 0) return;
        if (r.left < area.left - 0.5 || r.right > area.right + 0.5 || r.right > window.innerWidth + 0.5) {
          bad.push(`${(el.textContent ?? el.getAttribute('aria-label') ?? '').trim()} right=${Math.round(r.right)} area=${Math.round(area.right)}`);
        }
      });
    });
    return bad;
  });
}

for (const [name, path] of LISTS) {
  for (const width of DESKTOP_WIDTHS) {
    test(`«${name}» ${width}: кнопки действий видны целиком`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(path);
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
      await page.waitForTimeout(600);
      expect(await page.locator('[data-slot="row-actions"]').count()).toBeGreaterThan(0);
      expect(await clippedActions(page)).toEqual([]);
      if (width === 1280) await snap(page, `${name}-${width}`, { widths: [{ width, height: 900 }] });
      // прокрутка таблицы вправо до упора не должна уносить действия
      await page.evaluate(() =>
        document.querySelectorAll('[data-slot="table-container"]').forEach((c) => (c.scrollLeft = c.scrollWidth)),
      );
      expect(await clippedActions(page)).toEqual([]);
    });
  }
}

test('телефон 390: карточки с действиями без горизонтальной прокрутки', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const [name, path] of LISTS) {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(400);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), name).toBeLessThanOrEqual(0);
    if (name === 'contracts' || name === 'partner-orders') await snap(page, `${name}-390`, { widths: [{ width: 390, height: 844 }] });
  }
});
