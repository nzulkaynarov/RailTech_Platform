/**
 * МКП-1: страница проверки коммерческого предложения (/v/:код) — «Действует», «Срок истёк», «Заменено новой версией».
 * Dev-сборка с моком портального API (MSW): `E2E_SCREENS_SPEC=iq1-quote-verify` на конфиге playwright.screens.config.ts.
 */
import { expect, test } from '@playwright/test';
import { snap } from './helpers/shots';

const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;
const STATES = [
  ['quote-valid', 'Документ подлинный', 'quote-verify-valid'],
  ['quote-expired', 'Срок истёк', 'quote-verify-expired'],
  ['quote-superseded', 'Заменено новой версией', 'quote-verify-superseded'],
  ['quote-withdrawn', 'Документ отозван', 'quote-verify-withdrawn'],
] as const;

for (const size of SIZES) {
  for (const [code, badge, shot] of STATES) {
    test(`проверка предложения ${code}, ${String(size.width)}`, async ({ page }) => {
      await page.setViewportSize(size);
      await page.addInitScript(() => window.localStorage.setItem('cabinet.language', 'ru'));
      await page.goto(`/v/${code}`);
      await expect(page.getByText(badge, { exact: true }).first()).toBeVisible();
      await expect(page.getByText('QT-2026/014').first()).toBeVisible();
      await snap(page, shot, { widths: [size] });
    });
  }
}
