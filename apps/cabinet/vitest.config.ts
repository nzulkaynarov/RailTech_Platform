import path from 'node:path';
import { defineConfig, configDefaults } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    exclude: [...configDefaults.exclude, 'e2e/**'],
    // CSS не обрабатывается, кроме токенов: `telegram/theme.ts` читает палитру кабинета из них (`?raw`)
    css: { include: [/tokens\.generated\.css/] },
    // Сценарии экранов (ввод, диалоги, несколько запросов к моку) под параллельной нагрузкой дольше 5 с.
    testTimeout: 30_000,
    // On a developer machine the worker count is capped (memory, measured 2026-12-25); CI keeps the default.
    // Override: VITEST_LOCAL_WORKERS=<n> or --maxWorkers on the command line.
    maxWorkers: process.env.CI ? undefined : Number(process.env.VITEST_LOCAL_WORKERS ?? 4),
    // Адрес CRM формы «Я новый клиент» — мок MSW отвечает на любой origin.
    env: { VITE_CRM_URL: 'http://crm.test' },
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
});
