import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-NEXT-1: карточка проекта называет подписанта и даёт ему «Подписать» — то же окно, что из «Задач».
// Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-next-1`.
test.describe("SIGN-NEXT-1", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390] as const) {
    test(`подписать из карточки проекта, ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await loginAndWait(page, "director@demo.example");
      // Только мок: визы собраны, наша подпись ждёт этого директора
      await page.evaluate(() =>
        fetch("/api/v1/eds/projects/111/mock/signing-step", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            visas: "collected",
            awaiting: {
              waits_for: "sign_ours",
              who: [{ id: 3, name: "Демо Директоров" }],
              signing_approval_id: "d1a00000-0000-4000-8000-000000000001",
            },
          }),
        }),
      );
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
      await expect(page.getByTestId("project-awaiting")).toHaveText(
        "Ждём подпись: Демо Директоров",
      );
      await expectNoViolations(page, `project card ${String(width)}`);
      await settledScreenshot(page, "project-sign");

      await page.getByRole("button", { name: "Подписать", exact: true }).click();
      const window = page.getByRole("dialog");
      await expect(window.locator("canvas").first()).toBeVisible();
      await expectNoViolations(page, `sign window ${String(width)}`);
      await settledScreenshot(page, "project-sign-window");
    });
  }
});
