import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee, pickFiles } from "./support/fields";

// ИМП-1г-2 (ADR-0034): прежние входы «Загрузить прайс» и «Разобрать заявку» регистрируют импорт — «Импорт IMP-…» под формой
// ведёт в строку архива «Документы → Импорт», где исходный файл скачивается. Экраны проверки прежние. 1512 и 390.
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

test.describe("ИМП-1г-2: прежние входы регистрируют импорт", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: «Загрузить прайс» → «Импорт IMP-…» → строка архива с файлом`, async ({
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
      await expectNoViolations(page, `прайс ${String(width)}`);
      await settledScreenshot(page, `legacy-price-${String(width)}`);

      await link.click();
      await expect(page).toHaveURL(/\/eds\/imports\?import=[0-9a-f-]{36}/);
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByText(PRICE_FILE.name)).toBeVisible();
      await expect(panel.getByText("Платформа · Загрузка прайса")).toBeVisible();
      await expect(panel.getByRole("button", { name: "Скачать исходный файл" })).toBeVisible();
      // ИМП-1б-2: проверка ничего не записала — «Ждёт проверки», отмена открыта; «Завершён» ставит только применение
      await expect(panel.getByText("Ждёт проверки")).toBeVisible();
      await expect(panel.getByRole("button", { name: "Отменить импорт" })).toBeVisible();
      await expectNoViolations(page, `архив ${String(width)}`);
      await settledScreenshot(page, `legacy-price-archive-${String(width)}`);
    });

    test(`на ${String(width)}: «Разобрать заявку» → «Импорт IMP-…» → строка архива`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}?parse=1`);
      const dialog = page.getByRole("dialog", { name: "Разбор заявки" });
      await dialog.locator('input[type="file"]').setInputFiles(REQUEST_FILE);
      await expect(dialog.getByText("Обследование насосного агрегата · 6 шт.")).toBeVisible();
      const link = dialog
        .getByTestId("legacy-import")
        .getByRole("link", { name: /IMP-\d{4}-\d{4}/ });
      await expect(link).toBeVisible();
      await expectNoViolations(page, `заявка ${String(width)}`);
      await settledScreenshot(page, `legacy-request-${String(width)}`);

      await link.click();
      await expect(page).toHaveURL(/\/eds\/imports\?import=[0-9a-f-]{36}/);
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByText(REQUEST_FILE.name)).toBeVisible();
      await expect(panel.getByText("Платформа · Разбор заявки")).toBeVisible();
      await expect(panel.getByText("Ждёт проверки")).toBeVisible();
      await expect(panel.getByRole("button", { name: "Отменить импорт" })).toBeVisible();
      await expectNoViolations(page, `архив заявки ${String(width)}`);
      await settledScreenshot(page, `legacy-request-archive-${String(width)}`);
    });
  }
});
