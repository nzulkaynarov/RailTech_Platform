/**
 * CATALOG-INTL-1 · a partner who does not read Russian: the refused file, the report remarks and the unit by name, in
 * English (and the refusal in Uzbek). Dev build with the portal mock; screens go to docs/screens/CATALOG-INTL-1.
 */
import { expect, test, type Page } from '@playwright/test';
import { snap } from './helpers/shots';

const PARTNER = { roles: ['partner'], modules: ['my_products', 'catalog_requests', 'profile'] };
const WIDTHS = [
  { width: 1920, height: 1080 },
  { width: 1512, height: 982 },
  { width: 1280, height: 900 },
  { width: 390, height: 844 },
];

async function signIn(page: Page, language: 'en' | 'uz') {
  await page.clock.setFixedTime(new Date('2026-10-14T12:00:00+05:00'));
  await page.addInitScript(
    ([session, lang]) => {
      window.sessionStorage.setItem('cabinet.mock.session', session);
      window.localStorage.setItem('cabinet.language', lang);
      window.localStorage.setItem('rt-cab-sidebar-collapsed-v1', 'false');
    },
    [JSON.stringify({ role: 'actor', auth_method: 'magic_link', dataset: 'demo', access: PARTNER }), language] as const,
  );
}

async function check(page: Page, upload: string, button: string, submit: string, name: string) {
  await page.goto('/my-products');
  await page.getByRole('button', { name: button }).click();
  const dialog = page.getByRole('dialog');
  await dialog.locator('input[type="file"]').setInputFiles({ name, mimeType: 'application/octet-stream', buffer: Buffer.from([0x50, 0x4b, 3, 4]) });
  await dialog.getByRole('button', { name: submit }).click();
  await expect(dialog.getByText(upload)).toBeVisible();
}

test('file not accepted (en)', async ({ page }) => {
  await signIn(page, 'en');
  await check(page, 'File not accepted', 'Upload price list', 'Check the file', 'broken.xlsx');
  await snap(page, 'wizard-refused-en', { widths: WIDTHS });
});

test('file not accepted (uz)', async ({ page }) => {
  await signIn(page, 'uz');
  await check(page, 'Fayl qabul qilinmadi', 'Prays-list yuklaş', 'Faylni tekşiriş', 'broken.xlsx');
  await snap(page, 'wizard-refused-uz', { widths: WIDTHS });
});

test('check report with remarks (en)', async ({ page }) => {
  await signIn(page, 'en');
  await check(page, 'Check complete', 'Upload price list', 'Check the file', 'errors.xlsx');
  await snap(page, 'wizard-report-en', { widths: WIDTHS });
});

test('product sheet shows the unit by name (en)', async ({ page }) => {
  await signIn(page, 'en');
  await page.goto('/my-products?card=9005');
  await expect(page.getByRole('dialog').getByText('pcs', { exact: true })).toBeVisible();
  await snap(page, 'card-unit-en', { widths: WIDTHS });
});
