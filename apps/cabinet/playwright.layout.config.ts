import { defineConfig, devices } from '@playwright/test';

/**
 * CAB-LAYOUT-1 · the Cabinet's layout check: every screen on the portal mock (MSW), no stand. Geometry rules are the ones
 * of the Platform (`apps/platform/web/e2e/support/geometry.browser.ts`), plus axe. The reference screens (UI-REF-1) are
 * walked by the same config. It runs in CI (job `cabinet-layout`):
 *
 *   npm run test:e2e:layout
 */
const PORT = Number(process.env.E2E_LAYOUT_PORT ?? 5193);

export default defineConfig({
  testDir: './e2e',
  testMatch: /(layout|geometry-rules|reference-screens)\.spec\.ts$/,
  fullyParallel: true,
  workers: 2,
  // one retry: under load the dev server compiles a lazy page longer than the test waits; a layout defect fails twice
  retries: 1,
  forbidOnly: Boolean(process.env.CI),
  timeout: 60_000,
  expect: { timeout: 15_000 },
  // the last one keeps the list of known violations shrinking (e2e/support/geometry-reporter.ts)
  reporter: [['list'], ['./e2e/support/geometry-reporter.ts']],
  outputDir: 'test-results',
  use: {
    baseURL: `http://localhost:${PORT}`,
    locale: 'ru-RU',
    timezoneId: 'Asia/Tashkent',
    trace: 'off',
    screenshot: 'off',
  },
  webServer: {
    command: `VITE_PORTAL_MOCK=1 npx vite --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}/login`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1512, height: 900 } } },
    { name: 'tablet', use: { ...devices['Desktop Chrome'], viewport: { width: 820, height: 1180 }, hasTouch: true } },
    {
      name: 'phone',
      use: { ...devices['Desktop Chrome'], viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true },
    },
  ],
});
