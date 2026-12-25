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
        if (item.name === "sign" && width !== 1920) {
          await window.getByRole("button", { name: "Подписать", exact: true }).click();
          const confirm = page.getByRole("dialog", { name: /^Подписать .+\?$/ });
          await expect(confirm.getByText("ООО «Демо-Трейд»", { exact: true })).toBeVisible();
          await expectNoViolations(page, `sign confirm ${String(width)}`);
          await settledScreenshot(page, "sign-confirm");
        }
      });
    }

    test(`карточка проекта называет, чью визу ждут, ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await loginAndWait(page, "director@demo.example");
      // Только мок: по договору проекта 111 идут визы
      await page.evaluate(() =>
        fetch("/api/v1/eds/projects/111/mock/signing-step", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ visas: "pending" }),
        }),
      );
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
      await expect(page.getByTestId("project-awaiting")).toHaveText(
        "Ждём: визы по договору — Демо Бухгалтеров",
      );
      await expectNoViolations(page, `project card ${String(width)}`);
      await settledScreenshot(page, "project-waiting");
    });
  }
});
