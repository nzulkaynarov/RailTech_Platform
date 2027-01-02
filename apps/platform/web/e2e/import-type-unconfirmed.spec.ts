import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// IMPORT-TRUE-1: документ, который чтение не признало прайсом, открывается на выборе типа — без строк и без «Создать…»;
// окно «Импорт» называет типы и форматы из ответа сервера, дверь на странице — по тому же ответу.
const REVIEW = "/eds/imports?review=c0000000-0000-4000-8000-000000000170";

test.describe("Импорт: тип не подтверждён", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1920, 1512, 1280, 390]) {
    const height = width === 390 ? 844 : 982;

    test(`на ${String(width)}: без права на тип — кто выбирает, без строк и без «Создать…»`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "registrar@demo.example");
      await page.goto(REVIEW);
      await expect(page.getByText("Тип файла не определён")).toBeVisible();
      await expect(page.getByTestId("unknown-type-who")).toBeVisible();
      await expect(page.getByRole("button", { name: "Прайс", exact: true })).toHaveCount(0);
      await expect(page.getByRole("button", { name: /Создать (карточки|заявку)/ })).toHaveCount(0);
      await expect(page.getByRole("table")).toHaveCount(0);
      await expect(page.getByRole("link", { name: "Открыть регистрацию входящего" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Отменить импорт" })).toBeVisible();
      await expectNoViolations(page, `unconfirmed ${String(width)}`);
      await settledScreenshot(page, "review-type-nobody");
    });

    test(`на ${String(width)}: снабжение видит свои типы и называет «Прайс»`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "supply@demo.example");
      await page.goto(REVIEW);
      const price = page.getByRole("button", { name: "Прайс", exact: true });
      await expect(price).toBeVisible();
      await expect(page.getByRole("button", { name: "Заявка клиента" })).toBeVisible();
      await expectNoViolations(page, `unconfirmed supply ${String(width)}`);
      await settledScreenshot(page, "review-type-unknown");

      await price.click();
      await expect(page.getByText("Тип файла не определён")).toBeHidden();
    });

    test(`на ${String(width)}: снабженец открывает окно «Импорт» со страницы`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "supply@demo.example");
      await page.goto("/eds/imports");
      await page.getByRole("button", { name: "Импорт", exact: true }).click();
      const window = page.getByRole("dialog", { name: "Импорт" });
      await expect(window.getByText(/^Что можно загрузить: .*Прайс/)).toBeVisible();
      await expectNoViolations(page, `supply window ${String(width)}`);
      await settledScreenshot(page, "window-supply");
    });
  }
});
