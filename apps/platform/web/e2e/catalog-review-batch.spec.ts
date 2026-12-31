import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CATALOG-REVIEW-BATCH-1: очередь проверки партнёров пачками — выбор, категория, публикация с тем, что уйдёт партнёру,
// отказанные с причиной и возврат. Снабженец. Ширины: 1512, 1280, 1920 (ноутбук и монитор) и 390 (телефон).

test.describe("Каталог: очередь проверки пачками", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 1280, 390, 1920]) {
    test(`на ${String(width)}: выбрать → категория → опубликовать → вернуть отказанные`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/erp/catalog?review=waiting");
      await page.getByRole("checkbox", { name: "Выбрать все на странице" }).check();
      const bar = page.getByRole("region", { name: "Выбранные позиции" });
      await expect(bar.getByText("Выбрано: 3")).toBeVisible();
      await expectNoViolations(page, `bar ${String(width)}`);
      await settledScreenshot(page, "catalog-review-bar");

      await bar.getByRole("button", { name: "Указать категорию" }).click();
      const category = page.getByRole("dialog", { name: "Категория для карточек: 3" });
      await expect(category).toBeVisible();
      await expectNoViolations(page, `category ${String(width)}`);
      await settledScreenshot(page, "catalog-review-category");
      await category.getByRole("button", { name: "Отмена" }).click();

      await bar.getByRole("button", { name: "Опубликовать" }).click();
      const publish = page.getByRole("dialog", { name: "Опубликовать карточки: 3" });
      await expect(publish.getByText(/Партнёру уйдёт/)).toBeVisible();
      await expectNoViolations(page, `publish ${String(width)}`);
      await settledScreenshot(page, "catalog-review-publish");
      await publish.getByRole("button", { name: "Опубликовать" }).click();
      await expect(page.getByText("Опубликовано: 1 · Не прошли: 2")).toBeVisible();
      await expect(bar.getByText("Выбрано: 2")).toBeVisible();
      await expectNoViolations(page, `result ${String(width)}`);
      await settledScreenshot(page, "catalog-review-result");

      await bar.getByRole("button", { name: "Вернуть партнёру" }).click();
      const back = page.getByRole("dialog", { name: "Вернуть партнёру карточки: 2" });
      await back.getByLabel("Общий комментарий").fill("Добавьте фото изделий");
      await expect(back.getByText("Будут возвращены: 1")).toBeVisible();
      await expectNoViolations(page, `return ${String(width)}`);
      await settledScreenshot(page, "catalog-review-return");
      await back.getByRole("button", { name: "Вернуть" }).click();
      await expect(page.getByText("Возвращено: 1 · Не прошли: 1")).toBeVisible();
    });
  }

  for (const width of [1280, 390]) {
    test(`на ${String(width)}: вся очередь — предел за раз и письма двум партнёрам`, async ({
      page,
    }) => {
      await page.addInitScript(() => {
        window.localStorage.setItem("rt-pf-mock-review-crowd", "on");
      });
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/erp/catalog?review=waiting");
      await page.getByRole("checkbox", { name: "Выбрать все на странице" }).check();
      const bar = page.getByRole("region", { name: "Выбранные позиции" });
      await bar.getByRole("button", { name: "Выбрать все 513" }).click();
      await expect(bar.getByText("За один раз — первые 500 из 513.")).toBeVisible();
      await expectNoViolations(page, `limit ${String(width)}`);
      await settledScreenshot(page, "catalog-review-limit");

      await bar.getByRole("button", { name: "Опубликовать" }).click();
      const publish = page.getByRole("dialog", { name: "Опубликовать карточки: 500" });
      await expect(publish.getByText(/Партнёру уйдёт/)).toHaveCount(2);
      await expectNoViolations(page, `partners ${String(width)}`);
      await settledScreenshot(page, "catalog-review-partners");
    });
  }
});
