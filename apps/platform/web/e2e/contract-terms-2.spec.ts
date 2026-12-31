import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CONTRACT-TERMS-2: «Действуют в договоре» — только у одобренного «Правом» текста.
const WIDTHS = [1512, 1440, 1280, 390, 1920] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-104")}`;
const CASES = [
  ["approved", "Действуют в договоре:"],
  ["printed", "Примечания договора — решения «Права» не было:"],
  ["unprinted", "Примечания договора — решения «Права» не было, в договоре не печатаются:"],
] as const;

for (const width of WIDTHS) {
  for (const [notes, caption] of CASES) {
    test(`подпись действующего текста: ${notes}, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width < 600 ? 844 : 900 });
      await page.addInitScript(
        `window.localStorage.setItem("rt-pf-mock-contract-notes", "${notes}");`,
      );
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, PROJECT);
      const docs = page.getByRole("region", { name: "Документы проекта" });
      await docs.getByRole("button", { name: "Сформировать проект договора по КП" }).click();
      const block = docs.getByRole("region", { name: "Дополнительные условия" });
      await expect(block).toContainText(caption);
      // the toast about the formed draft covers the header: the shot is taken after it closes
      await expect(page.getByText("Проект договора сформирован.")).toHaveCount(0);
      await block.scrollIntoViewIfNeeded();
      await settledScreenshot(page, `contract-terms-2-${notes}`);
      await expectNoViolations(page, `условия договора: ${notes}`);
    });
  }
}
