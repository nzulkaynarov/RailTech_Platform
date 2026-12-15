import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ИМП-1г-2 (ADR-0034): прежний вход «Разобрать заявку» регистрирует импорт — «Импорт IMP-…» под формой
// виден номером; закрытое без добавления окно отменяет его, и в архиве он «Отменён». Экраны проверки прежние. 1512 и 390.
const REQUEST_FILE = {
  name: "заявка-насосная.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK\u0003\u0004 request"),
};

test.describe("ИМП-1г-2: прежние входы регистрируют импорт", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 390]) {
    test(`на ${String(width)}: «Разобрать заявку» → «Импорт IMP-…» → строка архива`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}?parse=1`);
      const dialog = page.getByRole("dialog", { name: "Разбор заявки" });
      await dialog.locator('input[type="file"]').setInputFiles(REQUEST_FILE);
      await expect(dialog.getByText("Обследование насосного агрегата · 6 шт.")).toBeVisible();
      // Пока окно открыто, номер импорта — текст: ссылка увела бы из окна и отменила бы импорт
      const registered = dialog.getByTestId("legacy-import");
      await expect(registered).toHaveText(/Импорт IMP-\d{4}-\d{4}/);
      await expect(registered.getByRole("link")).toHaveCount(0);
      const number = (await registered.textContent())?.replace("Импорт ", "") ?? "";
      await expectNoViolations(page, `заявка ${String(width)}`);
      await settledScreenshot(page, `legacy-request-${String(width)}`);

      await expect(dialog.getByRole("button", { name: /Добавить выбранные/ })).toBeVisible(); // разбор закончился
      // Окно закрыто без «Добавить выбранные»: импорт окна отменён (CALC-PARSE-REQUEST-FILE).
      // Путь «добавил выбранные → импорт завершён» — imp1b2-import-applied.spec.ts.
      await dialog.getByRole("button", { name: "Отмена" }).click();
      await expect(dialog).toHaveCount(0);
      await spaGoto(page, "/eds/imports");
      await expect(page.getByRole("heading", { level: 1, name: "Импорт" })).toBeVisible();
      await page.getByRole("link", { name: new RegExp(`Открыть импорт ${number}`) }).click();
      await expect(page).toHaveURL(/\/eds\/imports\?import=[0-9a-f-]{36}/);
      const panel = width === 390 ? page.getByRole("dialog") : page.locator("#pf-context-panel");
      await expect(panel.getByText(REQUEST_FILE.name)).toBeVisible();
      await expect(panel.getByText("Платформа · Разбор заявки")).toBeVisible();
      await expect(panel.getByText("Заявка клиента")).toBeVisible();
      await expect(panel.getByText("Отменён")).toBeVisible();
      await expect(panel.getByRole("button", { name: "Отменить импорт" })).toHaveCount(0);
      await expectNoViolations(page, `архив заявки ${String(width)}`);
      await settledScreenshot(page, `legacy-request-archive-${String(width)}`);
    });
  }
});
