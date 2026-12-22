/**
 * CAB-HOME-1 · главная кабинета «Что от вас нужно» на dev-сборке с моком портального API (MSW): клиент, партнёр, пустое
 * состояние и наблюдатель на 1440 и 390 px — снимок, axe (serious/critical = 0) и отсутствие горизонтальной прокрутки (`snap`).
 * Только вымышленные данные мока; «сегодня» — день фикстур (2026-10-14).
 *
 *   E2E_SCREENS_DIR=../../../../docs/screens/cab-home-1 E2E_SCREENS_SPEC=cab-home-1 npx playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const FIXTURE_NOW = new Date('2026-10-14T12:00:00+05:00');
const PARTNER = { roles: ['partner'], modules: ['my_products', 'catalog_requests', 'letters', 'messages', 'profile'] };

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(FIXTURE_NOW);
});

async function signIn(
  page: Page,
  role: 'actor' | 'viewer',
  dataset: 'demo' | 'empty' = 'demo',
  access?: { roles: string[]; modules: string[] },
  language: 'ru' | 'uz' | 'en' = 'ru',
) {
  await page.addInitScript(
    ([session, lang]) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', lang);
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
      window.localStorage.setItem('rt-cab-onboarding-dismissed', 'true');
    },
    [JSON.stringify({ role, auth_method: 'magic_link', dataset, access }), language] as const,
  );
}

const h1 = (page: Page, name: string) => expect(page.getByRole('heading', { level: 1, name })).toBeVisible();

test('клиент: «Что от вас нужно», «В работе у нас», «Ваш контакт»', async ({ page }) => {
  await signIn(page, 'actor');
  await page.goto('/');
  await h1(page, 'Что от вас нужно');
  await expect(page.getByRole('list', { name: 'Что от вас нужно' })).toBeVisible();
  await snap(page, 'home-client');
});

test('партнёр: запрос цены и заказ', async ({ page }) => {
  await signIn(page, 'actor', 'demo', PARTNER);
  await page.goto('/');
  await h1(page, 'Что от вас нужно');
  await expect(page.getByRole('list', { name: 'Что от вас нужно' })).toBeVisible();
  await snap(page, 'home-partner');
});

test('нечего решать: «Сейчас от вас ничего не нужно»', async ({ page }) => {
  await signIn(page, 'actor', 'empty');
  await page.goto('/');
  await expect(page.getByText('Сейчас от вас ничего не нужно')).toBeVisible();
  await snap(page, 'home-empty');
});

test('«Первые шаги» не сдвигают действия вниз', async ({ page }) => {
  await signIn(page, 'actor');
  await page.addInitScript(() => window.localStorage.removeItem('rt-cab-onboarding-dismissed'));
  await page.goto('/');
  await h1(page, 'Что от вас нужно');
  const list = page.getByRole('list', { name: 'Что от вас нужно' });
  await expect(list).toBeVisible();
  const top = (await list.boundingBox())?.y ?? 0;
  expect(top).toBeLessThan(220); // действия начинаются сразу под заголовком
  await snap(page, 'home-client-first-steps');
});

test('наблюдатель: действий нет, есть объяснение', async ({ page }) => {
  await signIn(page, 'viewer');
  await page.goto('/');
  await expect(page.getByText('Решения принимают коллеги с правом действовать')).toBeVisible();
  await snap(page, 'home-viewer');
});

for (const language of ['uz', 'en'] as const) {
  test(`клиент, ${language}`, async ({ page }) => {
    await signIn(page, 'actor', 'demo', undefined, language);
    await page.goto('/');
    await expect(page.getByRole('list').first()).toBeVisible();
    await snap(page, `home-client-${language}`);
  });
}

/** CAB-HOME-3: «Первые шаги» — шаги только для открытых разделов, одна колонка с полными названиями, консоль и сеть без лишнего. */
async function firstSteps(
  page: Page,
  role: 'actor' | 'viewer',
  access?: { roles: string[]; modules: string[] },
  dataset: 'demo' | 'empty' = 'demo',
) {
  const errors: string[] = [];
  const closed: string[] = [];
  const failed: string[] = [];
  page.on('response', (response) => {
    // /maintenance.json — проверка окна работ, её на dev-сервере нет (404 не про главную)
    if (response.status() >= 400 && !response.url().endsWith('/maintenance.json')) failed.push(`${response.status()} ${response.url()}`);
  });
  page.on('console', (message) => {
    if (message.type() === 'error' && !message.text().includes('404')) errors.push(message.text());
  });
  page.on('request', (request) => {
    if (/\/api\/portal\/v1\/(company|team)(\?|$)/.test(request.url())) closed.push(request.url());
  });
  await signIn(page, role, dataset, access);
  await page.addInitScript(() => window.localStorage.removeItem('rt-cab-onboarding-dismissed'));
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible();
  return { errors, closed, failed };
}

test('партнёр: «Первые шаги» без «Реквизитов» и «Команды», один столбец, консоль пустая', async ({ page }) => {
  const seen = await firstSteps(page, 'actor', PARTNER);
  await expect(page.getByText('Первые шаги в кабинете')).toBeVisible();
  await expect(page.getByText('Реквизиты компании')).toHaveCount(0);
  await expect(page.getByText('Пригласить коллег')).toHaveCount(0);
  expect(seen.closed).toEqual([]); // запросов к закрытым разделам нет
  expect(seen.failed).toEqual([]);
  expect(seen.errors).toEqual([]);
  await snap(page, 'home-partner-first-steps');
});

test('клиент: «Первые шаги» — реквизиты и команда с полными названиями, консоль пустая', async ({ page }) => {
  const seen = await firstSteps(page, 'actor', undefined, 'empty');
  await expect(page.getByText('Реквизиты компании')).toBeVisible();
  await expect(page.getByText('Пригласить коллег')).toBeVisible();
  expect(seen.errors).toEqual([]);
  await snap(page, 'home-client-first-steps-full');
});

test('наблюдатель: шагов, которые он не может сделать, нет', async ({ page }) => {
  const seen = await firstSteps(page, 'viewer');
  await expect(page.getByText('Реквизиты компании')).toHaveCount(0);
  await expect(page.getByText('Пригласить коллег')).toHaveCount(0);
  expect(seen.closed).toEqual([]);
  expect(seen.errors).toEqual([]);
  await snap(page, 'home-viewer-first-steps');
});
