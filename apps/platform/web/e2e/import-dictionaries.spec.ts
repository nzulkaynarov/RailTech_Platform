import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMPORT-DICT-1 (ADR-0034): справочник ERP — только через окно «Импорт»: «Загрузить» открывает окно, файл загружается в
// окне, проверка называет «Добавится N, изменится M, без изменений K» и «было → стало», «Записать» меняет значения
// справочника. MSW, без бэкенда. Снимки 1440 и 390 — docs/screens/import-dictionaries/.

const FILE = "code;name_ru\nUSD;Доллар США (демо)\nKZT;Тенге\nUZS;Узбекский сум\n";

test.describe("IMPORT-DICT-1: справочник через окно «Импорт»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390]) {
    test(`на ${String(width)}: загрузить файл в окне → проверка → записать → значение изменилось в справочнике`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");

      await spaGoto(page, "/admin/dictionaries?list=currencies");
      await expect(page.getByRole("button", { name: "Скачать" })).toBeVisible();
      await expect(page.getByText("Доллар США", { exact: true })).toBeVisible();
      await expectNoViolations(page, `справочники ${String(width)}`);
      await settledScreenshot(page, "dictionaries");

      await page.getByRole("button", { name: "Загрузить" }).click();
      const dialog = page.getByRole("dialog", { name: "Импорт" });
      await expect(dialog.getByRole("button", { name: "Скачать шаблон xlsx" })).toBeVisible();
      await expectNoViolations(page, `окно «Импорт» ${String(width)}`);
      await settledScreenshot(page, "window");

      await dialog.locator('input[type="file"]').setInputFiles({
        name: "currencies.csv",
        mimeType: "text/csv",
        buffer: Buffer.from(FILE),
      });
      await page
        .getByRole("dialog", { name: /^Импорт IMP-/ })
        .getByRole("link", { name: "Открыть проверку" })
        .click();

      const summary = page.getByText(/Добавится 1, изменится 1, без изменений 1\./);
      await expect(summary).toBeVisible();
      await expect(page.getByText("Название (рус.): Доллар США → Доллар США (демо)")).toBeVisible();
      await expectNoViolations(page, `проверка ${String(width)}`);
      await settledScreenshot(page, "check");

      await page.getByRole("button", { name: "Записать" }).click();
      await expect(page.getByText("Итог.")).toBeVisible();
      await expectNoViolations(page, `итог ${String(width)}`);
      await settledScreenshot(page, "done");
      const overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth",
      );
      expect(overflow).toBeLessThanOrEqual(0);

      // записанное видно в самом справочнике: изменённое название и новая валюта
      await spaGoto(page, "/admin/dictionaries?list=currencies");
      await expect(page.getByText("Доллар США (демо)", { exact: true })).toBeVisible();
      await expect(page.getByText("Тенге", { exact: true })).toBeVisible();
    });
  }
});
