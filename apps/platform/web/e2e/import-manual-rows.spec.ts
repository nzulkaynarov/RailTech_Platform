import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMP-ROWS: «Не прочитан» не тупик — «Открыть проверку» даёт пустую таблицу типа, строка вводится вручную;
// в окне прайса видны изготовитель и артикул.
test.describe("Импорт: строки вручную", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: «Не прочитан» → «Открыть проверку» → «Добавить строку» → изготовитель и артикул`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "registrar@demo.example");
      await page.goto("/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      await page.getByRole("link", { name: /Открыть импорт IMP-\d+-0140/ }).click();

      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByRole("button", { name: "Открыть проверку" })).toBeVisible();
      await expectNoViolations(page, `unreadable ${String(width)}`);
      await panel.getByRole("button", { name: "Открыть проверку" }).click();
      await expect(page).toHaveURL(/review=/);

      await page.getByRole("button", { name: "Добавить строку" }).click();
      const name = page.getByRole("textbox", { name: /^Название, строка 1/ });
      await name.fill("Реле РП-21");
      await name.blur();
      const brand = page.getByRole("textbox", { name: /^Изготовитель, строка 1/ });
      await brand.fill("Демо-реле");
      await brand.blur();
      const article = page.getByRole("textbox", { name: /^Артикул, строка 1/ });
      await article.fill("RP-21");
      await article.blur();
      await expect(page.getByRole("textbox", { name: /^Артикул, строка 1/ })).toHaveValue("RP-21");
      await expect(page.getByRole("textbox", { name: /^Изготовитель, строка 1/ })).toHaveValue(
        "Демо-реле",
      );
      await expectNoViolations(page, `manual row ${String(width)}`);
      await settledScreenshot(page, "import-manual-row");
    });

    test(`на ${String(width)}: окно прайса показывает изготовителя и артикул`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "registrar@demo.example");
      await page.goto("/eds/imports");
      await page.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }).click();
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await panel.getByRole("link", { name: "Открыть проверку" }).click();
      await expect(page.getByRole("textbox", { name: /^Изготовитель, строка 1/ })).toHaveValue(
        "Демо-насос",
      );
      await expect(page.getByRole("textbox", { name: /^Артикул, строка 1/ })).toHaveValue(
        "GV-100-16",
      );
      await expectNoViolations(page, `price review ${String(width)}`);
      await settledScreenshot(page, "import-price-maker");
    });
  }
});
