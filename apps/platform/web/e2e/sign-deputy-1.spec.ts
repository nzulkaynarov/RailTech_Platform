import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SIGN-DEPUTY-1: карточка проекта называет заместителя на визе и пишет, кто за кого её поставил.
// Снимки — `E2E_SCREENSHOT_DIR=docs/screens/sign-deputy-1`.
test.describe("SIGN-DEPUTY-1", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390] as const) {
    test(`deputy on the contract card, ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await loginAndWait(page, "accountant@demo.example");
      // Только мок: маршрут ждёт визу по праву, финансовую за держателя поставил заместитель
      await page.evaluate(
        (body) =>
          fetch("/api/v1/eds/projects/111/mock/signing-step", {
            method: "POST",
            headers: { "content-type": "application/json" },
            body,
          }),
        JSON.stringify({
          visas: "pending",
          number: "CT-2026-111",
          awaiting: {
            waits_for: "visas",
            signing_step: "visa",
            signing_approval_id: null,
            who: [{ id: 3, name: "Демо Юристов" }],
            deputies: [{ id: 4, name: "Демо Заместителев" }],
          },
          deputy_visas: [
            {
              visa: "finance",
              by: { id: 5, name: "Демо Заместителев" },
              on_behalf_of: { id: 6, name: "Демо Бухгалтеров" },
            },
          ],
        }),
      );
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-111")}`);
      await expect(page.getByTestId("project-awaiting")).toContainText(
        "Демо Юристов или заместитель: Демо Заместителев",
      );
      await expect(page.getByTestId("project-deputy-visa")).toHaveText(
        "Виза по финансам: Демо Заместителев за Демо Бухгалтеров",
      );
      await expectNoViolations(page, `project-deputy ${String(width)}`);
      await settledScreenshot(page, "project-deputy");
    });
  }
});
