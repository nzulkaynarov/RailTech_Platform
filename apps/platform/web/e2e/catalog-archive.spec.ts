import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CATALOG-ARCHIVE-1: «Товары»: «В архив» без вопроса, вид «В архиве», «Вернуть из архива», «Удалить» с подтверждением.
// Снабженец (erp.stock — полный). Ширины: 1440 и 1512 (ноутбук) и 390 (телефон).

test.describe("Каталог: архив и удаление", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 1512, 390]) {
    test(`на ${String(width)}: выбрать → «В архив» → «В архиве» → вернуть; карточка: используется и удаление`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/erp/catalog");
      await expect(page.getByRole("heading", { level: 1, name: "Товары" })).toBeVisible();
      await expect(
        page.getByRole("button", { name: /^Открыть позицию Кабель силовой/ }),
      ).toBeVisible();

      // выбор строк и панель «Выбрано N · В архив»: без вопроса
      await page.getByRole("checkbox", { name: "Выбрать: Пусконаладочные работы" }).check();
      await page.getByRole("checkbox", { name: "Выбрать: Монтаж насосного агрегата" }).check();
      const bar = page.getByRole("region", { name: "Выбранные позиции" });
      await expect(bar.getByText("Выбрано: 2")).toBeVisible();
      await expectNoViolations(page, `bar ${String(width)}`);
      await settledScreenshot(page, "catalog-archive-bar");
      await bar.getByRole("button", { name: "В архив" }).click();
      await expect(page.getByText(/В архиве: 2/)).toBeVisible();
      await expect(
        page.getByRole("button", { name: /^Открыть позицию Пусконаладочные/ }),
      ).toBeHidden();

      // вид «В архиве»: карточка из архива и «Вернуть из архива»
      await page.locator(".ant-select-selection-item", { hasText: "Все позиции" }).click();
      await page
        .locator(".ant-select-item-option")
        .filter({ hasText: /^В архиве/ })
        .click();
      await expect(
        page.getByRole("button", { name: /^Открыть позицию Пусконаладочные/ }),
      ).toBeVisible();
      await expectNoViolations(page, `archive ${String(width)}`);
      await settledScreenshot(page, "catalog-archive-view");
      await page.getByRole("checkbox", { name: "Выбрать: Пусконаладочные работы" }).check();
      await page
        .getByRole("region", { name: "Выбранные позиции" })
        .getByRole("button", { name: "Вернуть из архива" })
        .click();
      await expect(
        page.getByRole("button", { name: /^Открыть позицию Пусконаладочные/ }),
      ).toBeHidden();

      // карточка, которую используют: «Удалить» нет, названо где
      await spaGoto(page, "/erp/catalog?item=1");
      const used = page.getByRole("dialog", { name: "Кабель силовой ВВГнг 3×2,5" });
      await expect(used.getByText("Карточку нельзя удалить: она используется.")).toBeVisible();
      await expect(used.getByText(/КП: КП-2026-0071/)).toBeVisible();
      await expect(used.getByRole("button", { name: "Удалить", exact: true })).toHaveCount(0);
      await expectNoViolations(page, `used ${String(width)}`);
      await settledScreenshot(page, "catalog-archive-used");

      // карточка, которую не используют: «Удалить» с подтверждением
      await spaGoto(page, "/erp/catalog?item=5");
      const free = page.getByRole("dialog", { name: "Пусконаладочные работы" });
      await free.getByRole("button", { name: "Удалить", exact: true }).click();
      const confirm = page.getByRole("dialog", { name: /Удалить карточку/ });
      await expect(
        confirm.getByText(/документы товара, вложения и предложения партнёров/),
      ).toBeVisible();
      await expectNoViolations(page, `confirm ${String(width)}`);
      await settledScreenshot(page, "catalog-archive-delete");
      await confirm.getByRole("button", { name: "Удалить", exact: true }).click();
      await expect(page.getByText("Карточка удалена")).toBeVisible();
    });
  }
});
