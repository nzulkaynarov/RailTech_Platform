import { defineConfig, devices } from '@playwright/test';

/**
 * CAB-FIX-2, CAB-FIX-3 · все экраны кабинета на dev-сборке с моком (MSW): роли actor и viewer, 1440 и 390 px, axe и горизонтальная
 * прокрутка на каждом; снимки ключевых экранов, uz / en и тема Mini App (светлая и тёмная), CLS (CAB-FIX-3) — в docs/screens/cab-fix-3
 * (E2E_SCREENS_DIR), сводка — axe-summary.json там же. Без стенда. Запуск из apps/cabinet:
 *
 *   npm run test:e2e:screens
 *
 * Другой спек на том же конфиге — переменной E2E_SCREENS_SPEC (например, cat-card-2, CAT-CARD-2: `npm run test:e2e:cat-card`).
 */
const PORT = Number(process.env.E2E_SCREENS_PORT ?? 5191);

export default defineConfig({
  testDir: './e2e',
  // Спек выбирает E2E_SCREENS_SPEC (по умолчанию screens-mock): CAT-CARD-2 — `npm run test:e2e:cat-card`.
  testMatch: new RegExp(`${process.env.E2E_SCREENS_SPEC ?? 'screens-mock'}\\.spec\\.ts$`),
  workers: 1,
  timeout: 240_000,
  expect: { timeout: 10_000 },
  reporter: [['list'], ['./e2e/support/geometry-reporter.ts']],
  outputDir: 'test-results',
  use: {
    baseURL: `http://localhost:${PORT}`,
    locale: 'ru-RU',
    timezoneId: 'Asia/Tashkent',
    viewport: { width: 1440, height: 900 },
    trace: 'off',
    screenshot: 'off',
  },
  webServer: {
    command: `VITE_PORTAL_MOCK=1 npx vite --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}/login`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
});
