import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee, pickFiles } from "./support/fields";

// ИМП-1б-2 (ADR-0034 §4 п. 3, §6): прежний вход честен в архиве. Проверка прайса — «Ждёт проверки»; «Применить» закрывает импорт
// («Завершён») и пишет «Создано»: названия с переходом к карточке и цене; в списке архива — «Карточки · 2, цены · 2». Тот же
// путь для «Добавить выбранные» разбора заявки. 1512 и 390.
const PRICE_FILE = {
  name: "werk-nordlicht-price.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK\u0003\u0004 sample price list"),
};
const REQUEST_FILE = {
  name: "заявка-насосная.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK\u0003\u0004 request"),
};

test.describe("ИМП-1б-2: итог применения в архиве импорта", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: проверка прайса — «Ждёт проверки»; «Применить» — «Завершён» и «Создано» со ссылками`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/erp/catalog?part=import");
      await expect(page.getByRole("heading", { level: 1, name: "Загрузка прайса" })).toBeVisible();
      await chooseOrAddAddressee(page, "Werk Nordlicht GmbH", "Партнёр");
      await pickFiles(page.getByLabel("Файл прайса"), PRICE_FILE);
      await page.getByRole("button", { name: "Проверить" }).click();
      await expect(page.getByText("Проверка: ничего не записано")).toBeVisible();
      const link = page.getByTestId("legacy-import").getByRole("link", { name: /IMP-\d{4}-\d{4}/ });
      await expect(link).toBeVisible();

      // только проверка: в архиве «Ждёт проверки», созданного нет
      const number = (await link.textContent())?.replace("Импорт ", "") ?? "";
      await link.click();
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByText("Ждёт проверки")).toBeVisible();
      await expect(panel.getByTestId("import-created-list")).toHaveCount(0);
      await expectNoViolations(page, `проверка в архиве ${String(width)}`);
      await settledScreenshot(page, `price-checked-archive-${String(width)}`);

      // «Применить» на прежнем экране (тот же файл, тот же импорт): он закрывается
      await spaGoto(page, "/erp/catalog?part=import");
      await chooseOrAddAddressee(page, "Werk Nordlicht GmbH", "Партнёр");
      await pickFiles(page.getByLabel("Файл прайса"), PRICE_FILE);
      await page.getByRole("button", { name: "Проверить" }).click();
      await expect(page.getByText("Проверка: ничего не записано")).toBeVisible();
      const second =
        (await page.getByTestId("legacy-import").textContent())?.replace("Импорт ", "") ?? "";
      expect(second).not.toBe(number);
      await page.getByRole("button", { name: "Применить" }).click();
      await expect(page.getByText("Прайс загружен")).toBeVisible();
      await page
        .getByTestId("legacy-import")
        .getByRole("link", { name: new RegExp(second) })
        .click();
      await expect(panel.getByText("Завершён")).toBeVisible();
      const created = panel.getByTestId("import-created-list");
      await expect(created.getByRole("link").first()).toHaveAttribute(
        "href",
        /^\/erp\/catalog\?item=/,
      );
      await expect(panel.getByRole("button", { name: "Отменить импорт" })).toHaveCount(0);
      await expectNoViolations(page, `применён в архиве ${String(width)}`);
      await settledScreenshot(page, `price-applied-panel-${String(width)}`);

      // колонка «Создано» в списке архива — короткий текст (список открывается заново, как из меню)
      await spaGoto(page, "/erp/catalog");
      await spaGoto(page, "/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      // на 390 список — карточки без колонок: «Создано» там в боковом окне (снимок выше)
      if (width > 600)
        await expect(page.getByText(/Карточки · \d+, цены · \d+/).first()).toBeVisible();
      await expectNoViolations(page, `архив ${String(width)}`);
      await settledScreenshot(page, `archive-created-${String(width)}`);
    });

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

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: повреждённый прайс — экран говорит, что файл не читается, «Проверить» снова доступна`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/erp/catalog?part=import");
      await chooseOrAddAddressee(page, "Werk Nordlicht GmbH", "Партнёр");
      await pickFiles(page.getByLabel("Файл прайса"), {
        ...PRICE_FILE,
        name: "damaged-price.xlsx",
      });
      await page.getByRole("button", { name: "Проверить" }).click();
      await expect(
        page.getByText("Файл не читается: он повреждён или это не таблица."),
      ).toBeVisible();
      await expect(page.getByRole("button", { name: "Проверить" })).toBeEnabled();
      await expectNoViolations(page, `повреждённый прайс ${String(width)}`);
      await settledScreenshot(page, "price-unreadable");
    });
  }
});
