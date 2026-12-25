import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CONTRACT-SIGN-1: окна визы и подписи показывают, что визируют и подписывают, — клиента, номер, сумму и сам документ.
// Снимки — `E2E_SCREENSHOT_DIR=docs/screens/contract-sign-1`.
const WINDOWS = [
  { name: "sign", user: "director@demo.example", id: "d1a00000-0000-4000-8000-000000000001" },
  { name: "visa", user: "accountant@demo.example", id: "d1a00000-0000-4000-8000-000000000003" },
] as const;

test.describe("CONTRACT-SIGN-1", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 1920, 390] as const) {
    for (const item of WINDOWS) {
      test(`${item.name}: документ виден в окне решения, ${String(width)}`, async ({ page }) => {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
        await loginAndWait(page, item.user);
        await spaGoto(page, `/dashboard/queue?signing=${item.id}`);
        const window = page.getByRole("dialog");
        await expect(window.getByText("ООО «Демо-Трейд»", { exact: true })).toBeVisible();
        await expect(window.getByText(/^Договор № CT-2026-01\d$/)).toBeVisible();
        await expect(window.locator("canvas").first()).toBeVisible();
        await expectNoViolations(page, `${item.name} ${String(width)}`);
        await settledScreenshot(page, item.name);
      });
    }
  }
});
