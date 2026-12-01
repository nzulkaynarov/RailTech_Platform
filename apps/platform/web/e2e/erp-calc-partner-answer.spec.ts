import { expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";

// ЦЕНА-ОТВЕТ на MSW: цена из ответа партнёра (без срока действия) стоит в закупке строки и подписана «партнёр · от даты»;
// снимки 1512 и 390, axe без нарушений.
const NUMBER = "ЗВ-2026-121";
const WIDTHS = [
  [1512, 982],
  [390, 844],
] as const;

test("цена из ответа партнёра подписана в строке: партнёр и дата", async ({ page }) => {
  await loginAndWait(page, "supply@demo.example");
  for (const [width, height] of WIDTHS) {
    await page.setViewportSize({ width, height });
    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();

    const answered = page
      .getByTestId("partner-source")
      .filter({ hasText: /· от \d{2}\.\d{2}\.\d{4}/ });
    await expect(answered).toHaveCount(1);
    await expect(answered).toContainText("ООО");
    await expect(answered).not.toContainText("partner.");
    await answered.scrollIntoViewIfNeeded();
    await page.evaluate(
      `document.querySelectorAll(".pf-fp-scroll").forEach((region) => { region.scrollLeft = region.scrollWidth; })`,
    );
    await settledScreenshot(page, `answer-price`);
    await expectNoViolations(page, `расчёт с ценой из ответа партнёра, ${String(width)} px`);
  }
});
