import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMP-ROWS: «Не прочитан» не тупик — «вручную» открывает пустую таблицу выбранного типа, строка добавляется.
test.describe("Импорт: строки вручную", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390]) {
    test(`на ${String(width)}: «Не прочитан» → «Прайс — вручную» → пустая таблица → «Добавить строку»`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "registrar@demo.example");
      await page.goto("/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      await page.getByRole("link", { name: /Открыть импорт IMP-\d+-0140/ }).click();

      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByRole("button", { name: "Прайс — вручную" })).toBeVisible();
      await expectNoViolations(page, `unreadable ${String(width)}`);
      await settledScreenshot(page, "import-manual-card");

      await panel.getByRole("button", { name: "Прайс — вручную" }).click();
      await expect(page).toHaveURL(/review=/);
      await expect(page.getByRole("button", { name: "Добавить строку" })).toBeVisible();
      await expectNoViolations(page, `empty review ${String(width)}`);
      await settledScreenshot(page, "import-manual-review");
    });
  }
});
