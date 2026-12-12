import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { pickFiles } from "./support/fields";

// ИМП-6, прайс каталога: «Загрузить прайс» открывает общее окно «Импорт» (тип «прайс»), проверка до записи называет причину
// по строке, итог создания полный. MSW, без бэкенда. Снимки 1440 и 390 — docs/screens/import-price-parity/.

const PRICE_FILE = {
  name: "werk-nordlicht-price.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK\u0003\u0004 sample price list"),
};
const AWAITING = "c0000000-0000-4000-8000-000000000144";

test.describe("ИМП-6: прайс каталога через общее окно", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390]) {
    test(`на ${String(width)}: каталог → окно «Импорт» → проверка с ошибкой строки → итог`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/erp/catalog");
      const open = page.getByRole("link", { name: "Загрузить прайс" });
      await expect(open).toBeVisible();
      await settledScreenshot(page, "catalog");

      await open.click();
      const dialog = page.getByRole("dialog", { name: "Импорт" });
      await expect(dialog.getByRole("button", { name: "Скачать шаблон xlsx" })).toBeVisible();
      await expectNoViolations(page, `окно ${String(width)}`);
      await settledScreenshot(page, "window");
      await pickFiles(dialog.getByLabel("Выбрать файл"), PRICE_FILE);
      await expect(dialog.getByText(/Импорт IMP-\d{4}-\d{4}/)).toBeVisible();
      await page.evaluate("window.__rtMockSettleImports?.()");
      await expect(dialog.getByRole("link", { name: "Открыть проверку" })).toBeVisible();
      await settledScreenshot(page, "window-done");

      // проверка до записи: поставщик выбран, цена одной строки испорчена
      await spaGoto(page, `/eds/imports?review=${AWAITING}`);
      await page.evaluate(async (id) => {
        await fetch(`/api/v1/erp/imports/${id}/header`, {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ supplier_company_id: 5, valid_from: null, valid_until: null }),
        });
      }, AWAITING);
      await spaGoto(page, `/eds/imports?review=${AWAITING}`);
      // длинный прайс проверяется фоном: пока идёт — «Проверяю…», затем итог
      await page.evaluate("window.__rtMockDelayImportJobs?.(2)");
      const price = page.getByLabel(/^Цена, строка 2/);
      await price.fill("abc");
      await price.blur();
      await expect(page.getByText("Проверяю…")).toBeVisible();
      await page.getByText("Проверяю…").scrollIntoViewIfNeeded();
      await settledScreenshot(page, "checking");
      await expect(page.getByTestId("price-report-check")).toContainText(
        "пропустим из-за ошибок: 1",
      );
      await expect(page.locator('[data-check="error"]').first()).toContainText("цена не число");
      await expectNoViolations(page, `проверка ${String(width)}`);
      await page.getByTestId("price-report-check").scrollIntoViewIfNeeded();
      await settledScreenshot(page, "check");

      await page.getByRole("button", { name: /Создать карточки и цены$/ }).click();
      await expect(page.getByText("Идёт запись…")).toBeVisible();
      await expect(page.getByTestId("price-report-done")).toContainText("создано карточек: 1");
      await expectNoViolations(page, `итог ${String(width)}`);
      await page.getByTestId("price-report-done").scrollIntoViewIfNeeded();
      await settledScreenshot(page, "done");
    });
  }
});
