import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMP-DEADEND: файл, тип которого не определён, не оставляет импорт без действия — один выбор, и файл читается заново.
test.describe("Импорт: тип файла не определён", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: «Что это за файл?» → один выбор → «Ждёт проверки» с типом`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "registrar@demo.example");
      await page.goto("/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      await page.getByRole("link", { name: /Открыть импорт IMP-\d+-0142/ }).click();

      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByText("Не прочитан")).toBeVisible();
      await expect(panel.getByText("тип файла не определён")).toBeVisible();
      await expect(panel.getByText("Что это за файл?")).toBeVisible();
      await expect(panel.getByRole("button", { name: "Заявка клиента" })).toBeVisible();
      await expectNoViolations(page, `unknown type ${String(width)}`);
      await settledScreenshot(page, "import-unknown-type");

      await panel.getByRole("button", { name: "Прайс поставщика" }).click();
      await expect(panel.getByText("Ждёт проверки")).toBeVisible();
      await expect(panel.getByText("Прайс", { exact: true })).toBeVisible();
      await expect(panel.getByText("Что это за файл?")).toBeHidden();
      await expect(panel.getByRole("link", { name: "Открыть загрузку прайса" })).toBeVisible();
      await expect(panel.getByRole("button", { name: "Прайс поставщика" })).toBeDisabled();
      await expect(panel.getByRole("button", { name: "Заявка клиента" })).toBeEnabled();
      await expectNoViolations(page, `chosen type ${String(width)}`);
      await settledScreenshot(page, "import-type-chosen");
    });
  }
});
