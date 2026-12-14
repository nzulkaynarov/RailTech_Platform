import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMPORT-DICT-1 (ADR-0034): справочник файлом — только через окно «Импорт»: «Загрузить» на экране справочников открывает
// окно, проверка называет «Добавится N, изменится M, без изменений K» и «было → стало», итог — тот же. MSW, без бэкенда.
// Снимки 1440 и 390 — docs/screens/import-dictionaries/.

const DICTIONARY_IMPORT = "c0000000-0000-4000-8000-000000000160";

test.describe("IMPORT-DICT-1: справочник через окно «Импорт»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390]) {
    test(`на ${String(width)}: «Загрузить» открывает окно, проверка и итог называют «было → стало»`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");

      await spaGoto(page, "/admin/dictionaries?list=currencies");
      await expect(page.getByRole("button", { name: "Скачать" })).toBeVisible();
      await expectNoViolations(page, `справочники ${String(width)}`);
      await settledScreenshot(page, "dictionaries");

      await page.getByRole("button", { name: "Загрузить" }).click();
      const dialog = page.getByRole("dialog", { name: "Импорт" });
      await expect(dialog.getByRole("button", { name: "Скачать шаблон xlsx" })).toBeVisible();
      await expectNoViolations(page, `окно «Импорт» ${String(width)}`);
      await settledScreenshot(page, "window");

      await spaGoto(page, `/eds/imports?review=${DICTIONARY_IMPORT}`);
      await page.locator("#dictionary-kind").click();
      await page.getByTitle("Страны").click();
      const summary = page.getByText(/Добавится 1, изменится 1, без изменений 1\./);
      await expect(summary).toBeVisible();
      await expect(page.getByText("Название (рус.): Казахстан → Казахстан (РК)")).toBeVisible();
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
    });
  }
});
