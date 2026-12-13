import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ИМП-1б-2 (ADR-0034 §4 п. 3, §6): прежний вход честен в архиве. Проверка прайса — «Ждёт проверки»; «Применить» закрывает импорт
// («Завершён») и пишет «Создано»: названия с переходом к карточке и цене; в списке архива — «Карточки · 2, цены · 2». Тот же
// путь для «Добавить выбранные» разбора заявки. 1512 и 390.
const REQUEST_FILE = {
  name: "заявка-насосная.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK\u0003\u0004 request"),
};

test.describe("ИМП-1б-2: итог применения в архиве импорта", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: «Добавить выбранные» закрывает импорт заявки и даёт ссылку «Открыть заявку» в карточке импорта`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}?parse=1`);
      const dialog = page.getByRole("dialog", { name: "Разбор заявки" });
      await dialog.locator('input[type="file"]').setInputFiles(REQUEST_FILE);
      await expect(dialog.getByText("Обследование насосного агрегата · 6 шт.")).toBeVisible();
      const number = await dialog
        .getByTestId("legacy-import")
        .getByRole("link", { name: /IMP-\d{4}-\d{4}/ })
        .textContent();
      await dialog.getByRole("button", { name: /^Добавить выбранные/ }).click();
      await expect(dialog).toHaveCount(0);

      await spaGoto(page, "/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      await page
        .getByRole("link", {
          name: new RegExp(`Открыть импорт ${number?.replace("Импорт ", "") ?? ""}`),
        })
        .click();
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByText("Завершён")).toBeVisible();
      // у импорта заявки результат один — ссылка «Открыть заявку …» на /erp/calc/<номер>, списка «Создано» нет
      const openRequest = panel.getByTestId("import-open-request");
      await expect(openRequest.getByRole("link", { name: /^Открыть заявку ЗВ-/ })).toHaveAttribute(
        "href",
        /^\/erp\/calc\/[^/?]+$/,
      );
      await expect(panel.getByTestId("import-created-list")).toHaveCount(0);
      await expectNoViolations(page, `заявка применена ${String(width)}`);
      await settledScreenshot(page, `request-applied-panel-${String(width)}`);
    });
  }
});
