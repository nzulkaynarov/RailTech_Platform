/**
 * КАБ-ДЕЙСТВИЯ · списки Кабинета на любой ширине и с любыми данными (ui-standard §16.3): таблица без прокрутки вбок,
 * ни одна ячейка и ни один заголовок не лежат под соседней колонкой, кнопки действий видны целиком, длинное значение
 * обрезается многоточием и показывается подсказкой. Проверяется на демо-данных и на «длинных» (93 символа в каждой ячейке).
 * Снимки «до» (старый ResponsiveList): CABACT_PHASE=before — только снимки, без проверок.
 * Запуск из apps/cabinet: E2E_SCREENS_DIR=../../../../docs/screens/cabact E2E_SCREENS_SPEC=cabact-row-actions \
 *   npx playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const BEFORE = process.env.CABACT_PHASE === 'before';
const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');
const DUAL = {
  roles: ['client', 'partner'],
  modules: ['catalog_requests', 'quotes', 'documents', 'contracts', 'invoices', 'acts', 'deliveries', 'messages', 'company', 'team', 'profile', 'my_products', 'letters'],
};
const DESKTOP_WIDTHS = [1024, 1280, 1512, 1920] as const;
/** Списки, для которых кладём снимки в docs/screens/cabact (остальные — только проверки). */
const SHOT = new Set(['contracts', 'invoices', 'acts', 'documents', 'partner-orders', 'quotes']);
const SHOT_LONG = new Set(['contracts', 'invoices', 'partner-orders']);
const LONG = 'Общество с ограниченной ответственностью «Северо-Западная транспортно-логистическая компания «Восток-Сервис»'.slice(0, 93).trim();
/** [имя, адрес, есть ли колонка «Действия»]: все списки на ResponsiveList. */
const LISTS: Array<[string, string, boolean]> = [
  ['contracts', '/contracts', true],
  ['invoices', '/invoices', true],
  ['acts', '/acts', true],
  ['documents', '/documents', true],
  ['partner-orders', '/partner/orders', true],
  ['requests', '/requests', false],
  ['quotes', '/quotes', false],
  ['letters', '/letters', false],
  ['my-products', '/my-products', false],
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

/** Во всех ячейках данных (кроме действий и статусов — у статуса словарь короткий) — длинное значение: проверка «что будет с длинным названием компании». */
async function stuffLongValues(page: Page, long: string): Promise<void> {
  await page.evaluate((text) => {
    document.querySelectorAll('tbody td:not(:has([data-slot="row-actions"]))').forEach((clip) => {
      const walker = document.createTreeWalker(clip, NodeFilter.SHOW_TEXT);
      const nodes: Text[] = [];
      for (let n = walker.nextNode(); n; n = walker.nextNode()) if ((n.nodeValue ?? '').trim() && !n.parentElement?.closest('[data-slot="badge"]')) nodes.push(n as Text);
      nodes.forEach((n) => (n.nodeValue = text));
    });
  }, long);
  // перекладка после подстановки: сдвиг ширины окна заставляет список заново измерить таблицу, как при новых данных
  const size = page.viewportSize();
  if (size) {
    await page.setViewportSize({ width: size.width + 1, height: size.height });
    await page.setViewportSize(size);
  }
  await page.waitForTimeout(300);
}

interface Layout {
  tables: number;
  scrollPx: number[];
  clippedActions: string[];
  overlaps: string[];
  headClipped: string[];
  clippedValues: string[];
}

/** Геометрия всех таблиц на странице: прокрутка вбок, наложение ячеек, обрезанные заголовки, действия, обрезанные значения. */
async function layout(page: Page): Promise<Layout> {
  return page.evaluate(() => {
    const out: Layout = { tables: 0, scrollPx: [], clippedActions: [], overlaps: [], headClipped: [], clippedValues: [] };
    document.querySelectorAll('[data-slot="table-container"]').forEach((container) => {
      out.tables += 1;
      const area = container.getBoundingClientRect();
      out.scrollPx.push(container.scrollWidth - container.clientWidth);
      container.querySelectorAll('th').forEach((th) => {
        if (th.scrollWidth > th.clientWidth + 1) out.headClipped.push((th.textContent ?? '').trim());
      });
      container.querySelectorAll('tr').forEach((tr) => {
        const cells = Array.from(tr.children) as HTMLElement[];
        for (let i = 1; i < cells.length; i += 1) {
          const prev = cells[i - 1].getBoundingClientRect();
          const cur = cells[i].getBoundingClientRect();
          if (cur.left < prev.right - 1) out.overlaps.push(`${(cells[i].textContent ?? '').trim().slice(0, 20)} left=${Math.round(cur.left)} prevRight=${Math.round(prev.right)}`);
        }
      });
      container.querySelectorAll('[data-slot="row-actions"]').forEach((box) => {
        box.querySelectorAll('button, a').forEach((el) => {
          const r = el.getBoundingClientRect();
          if (r.width === 0) return;
          if (r.left < area.left - 0.5 || r.right > area.right + 0.5 || r.right > window.innerWidth + 0.5) {
            out.clippedActions.push(`${(el.textContent ?? el.getAttribute('aria-label') ?? '').trim()} right=${Math.round(r.right)} area=${Math.round(area.right)}`);
          }
        });
      });
      container.querySelectorAll<HTMLElement>('[data-slot="clip"]').forEach((clip) => {
        if (clip.scrollWidth > clip.clientWidth + 1 || clip.scrollHeight > clip.clientHeight + 1) out.clippedValues.push((clip.textContent ?? '').trim());
      });
    });
    return out;
  });
}

async function openList(page: Page, path: string, width: number): Promise<void> {
  await page.setViewportSize({ width, height: 900 });
  await page.goto(path);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  // the list itself, not only the heading: on a loaded machine the data may still be on its way after a fixed pause
  await expect(page.locator('tbody tr').first()).toBeVisible();
  await page.waitForTimeout(600);
}

function expectFits(l: Layout, label: string): void {
  expect(l.scrollPx.filter((px) => px > 1), `${label}: таблица прокручивается вбок`).toEqual([]);
  expect(l.overlaps, `${label}: ячейка под соседней колонкой`).toEqual([]);
  expect(l.headClipped, `${label}: обрезан заголовок колонки`).toEqual([]);
  expect(l.clippedActions, `${label}: кнопки действий обрезаны`).toEqual([]);
}

for (const [name, path, hasActions] of LISTS) {
  for (const width of DESKTOP_WIDTHS) {
    test(`«${name}» ${width}: демо-данные помещаются без прокрутки, действия видны`, async ({ page }) => {
      await openList(page, path, width);
      if (BEFORE) {
        if (SHOT.has(name) && (width === 1280 || width === 1512)) await snap(page, `${name}-before`, { widths: [{ width, height: 900 }], blocking: false });
        return;
      }
      const l = await layout(page);
      expect(l.tables).toBeGreaterThan(0);
      if (hasActions) expect(await page.locator('[data-slot="row-actions"]').count()).toBeGreaterThan(0);
      expectFits(l, `${name} ${width}`);
      if (width >= 1280) expect(l.clippedValues, `${name} ${width}: на демо-данных значения не обрезаются`).toEqual([]);
      if (SHOT.has(name) && (width === 1280 || width === 1512)) await snap(page, `${name}`, { widths: [{ width, height: 900 }] });
    });

    test(`«${name}» ${width}: длинное значение в каждой ячейке — без прокрутки, с подсказкой`, async ({ page }) => {
      await openList(page, path, width);
      await stuffLongValues(page, LONG);
      if (BEFORE) {
        if (SHOT_LONG.has(name) && width === 1512) await snap(page, `${name}-long-before`, { widths: [{ width, height: 900 }], blocking: false });
        return;
      }
      const l = await layout(page);
      expect(l.tables).toBeGreaterThan(0);
      expectFits(l, `${name} ${width} long`);
      // подсказка: при наведении на обрезанное значение в title — полный текст
      const clip = page.locator('tbody [data-slot="clip"]', { hasText: LONG.slice(0, 40) }).filter({ has: page.locator('xpath=self::*') });
      const clipped = await page.evaluate(() => {
        const el = Array.from(document.querySelectorAll<HTMLElement>('tbody [data-slot="clip"]')).find((c) => c.scrollWidth > c.clientWidth + 1 || c.scrollHeight > c.clientHeight + 1);
        el?.setAttribute('data-probe', '1');
        return Boolean(el);
      });
      if (clipped) {
        const probe = page.locator('[data-probe="1"]');
        await probe.hover();
        await expect(probe).toHaveAttribute('title', /Общество с ограниченной/);
      }
      expect(await clip.count()).toBeGreaterThan(0);
      if (SHOT_LONG.has(name) && width === 1512) await snap(page, `${name}-long`, { widths: [{ width, height: 900 }], axe: false, blocking: false });
    });
  }
}

test('телефон 390: карточки без горизонтальной прокрутки, в том числе с длинными значениями', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const [name, path] of LISTS) {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(400);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), name).toBeLessThanOrEqual(0);
    if (SHOT.has(name) && name !== 'documents') await snap(page, `${name}${BEFORE ? '-before' : ''}`, { widths: [{ width: 390, height: 844 }], blocking: !BEFORE });
    await page.evaluate((text) => {
      document.querySelectorAll('ul[aria-label] li span').forEach((el) => {
        if (el.children.length === 0 && (el.textContent ?? '').trim() && !el.classList.contains('shrink-0') && !el.closest('[data-slot="badge"]')) el.textContent = text;
      });
    }, LONG);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${name} long`).toBeLessThanOrEqual(0);
  }
});

test('поставки: страница без горизонтальной прокрутки на всех ширинах, в том числе с длинными значениями', async ({ page }) => {
  for (const width of [390, ...DESKTOP_WIDTHS]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/deliveries');
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await page.waitForTimeout(500);
    await page.evaluate((text) => {
      document.querySelectorAll('main li span, main li p').forEach((el) => {
        if (el.children.length === 0 && (el.textContent ?? '').trim()) el.textContent = text;
      });
    }, LONG);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `deliveries ${width}`).toBeLessThanOrEqual(0);
  }
});
