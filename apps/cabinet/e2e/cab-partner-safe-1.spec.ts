/**
 * CAB-PARTNER-SAFE-1 · журнал безопасности и слова о правах на dev-сборке с моком портального API: контакт компании-партнёра
 * («Профиль» → «Безопасность») и контакт клиента («Компания»), ru и en. Запуск из apps/cabinet:
 *   E2E_SCREENS_DIR=../../../../docs/screens/cab-partner-safe-1 E2E_SCREENS_SPEC=cab-partner-safe-1 npx playwright test -c playwright.screens.config.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const SIZES = [
  { width: 1512, height: 982 },
  { width: 1280, height: 900 },
  { width: 390, height: 844 },
] as const;

const PARTNER = { roles: ['partner'], modules: ['my_products', 'letters', 'messages', 'profile'] };

async function prepare(page: Page, lang: 'ru' | 'en', access?: typeof PARTNER) {
  await page.route('https://telegram.org/**', (route) => route.fulfill({ contentType: 'text/javascript', body: '' }));
  await page.addInitScript(
    ([session, language]) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', language);
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    [JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo', access }), lang] as const,
  );
}

for (const lang of ['ru', 'en'] as const) {
  const journal = lang === 'ru' ? 'Журнал безопасности компании' : 'Company Security Log';

  test(`партнёр, ${lang}: «Профиль» → «Безопасность» по ссылке из письма`, async ({ page }) => {
    await prepare(page, lang, PARTNER);
    await page.goto('/profile#security');
    await expect(page.getByRole('list', { name: journal })).toBeVisible();
    await snap(page, `partner-profile-${lang}`, { widths: SIZES });
  });

  test(`клиент, ${lang}: журнал на «Компании», в «Профиле» его нет`, async ({ page }) => {
    await prepare(page, lang);
    await page.goto('/profile');
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await expect(page.locator('#security')).toHaveCount(0);
    await snap(page, `client-profile-${lang}`, { widths: SIZES });
    await page.goto('/company');
    await expect(page.getByRole('list', { name: journal })).toBeVisible();
    await snap(page, `client-company-${lang}`, { widths: SIZES });
  });
}
