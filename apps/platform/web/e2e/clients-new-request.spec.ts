import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CLIENTS-NEW-REQUEST на MSW: «Контрагенты» → «Новая заявка» открывает форму «Создать заявку» с секцией «Клиент».
// Снимки 1440 и 390 с axe.
const dir = process.env["E2E_SCREENSHOT_DIR"];

for (const width of [1440, 390] as const) {
  test(
    `«Контрагенты» → «Новая заявка» открывает форму с секцией «Клиент», ${String(width)}`,
    { tag: "@mobile" },
    async ({ page }) => {
      test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/crm/clients");
      await expect(page.getByRole("button", { name: "Добавить партнёра" })).toBeVisible();
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/list-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "контрагенты с кнопкой «Новая заявка»");

      await page.getByRole("link", { name: "Новая заявка" }).click();
      await expect(page.getByRole("heading", { name: "Создать заявку" })).toBeVisible();
      await expect(page.getByRole("heading", { name: "Клиент", exact: true })).toBeVisible();
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/form-${String(width)}.png`, fullPage: true });
      await expectNoViolations(page, "форма заявки из «Контрагентов»");
    },
  );
}
