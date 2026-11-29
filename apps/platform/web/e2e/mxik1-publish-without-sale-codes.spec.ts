import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// МХИК-1: карточка иностранного поставщика (код из 6 цифр, без МХИК и сертификата) публикуется; под кнопками две группы —
// «Для публикации» (закрывает) и «К продаже» (не закрывает). Снимки — docs/screens/mxik1.
const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

for (const size of SIZES) {
  test(`карточка без МХИК и полного кода публикуется (${String(size.width)})`, async ({ page }) => {
    await page.setViewportSize(size);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/catalog?item=7");
    const drawer = page.getByRole("dialog", { name: "Шайба пружинная 20" });
    await expect(drawer.getByTestId("catalog-saleMissing")).toHaveText(
      /К продаже: полный код ТН ВЭД, код МХИК \(ИКПУ\)\./,
    );
    await expect(drawer.getByTestId("catalog-missing")).toHaveCount(0);
    await expect(drawer.getByRole("button", { name: "Опубликовать" })).toBeEnabled();
    await drawer.getByRole("button", { name: "Указать МХИК" }).scrollIntoViewIfNeeded();
    await expectNoViolations(page, "карточка: две группы");
    await settledScreenshot(page, "card-publishable");
  });

  test(`карточка без категории: «Для публикации» закрывает, «К продаже» нет (${String(size.width)})`, async ({
    page,
  }) => {
    await page.setViewportSize(size);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/catalog?item=5");
    const drawer = page.getByRole("dialog", { name: "Пусконаладочные работы" });
    await expect(drawer.getByTestId("catalog-missing")).toHaveText(/Для публикации: категория\./);
    await expect(drawer.getByTestId("catalog-saleMissing")).toHaveText(/К продаже: код МХИК/);
    await expect(drawer.getByRole("button", { name: "Опубликовать" })).toBeDisabled();
    await expectNoViolations(page, "карточка: закрыта категорией");
    await settledScreenshot(page, "card-blocked");
  });

  test(`список позиций (${String(size.width)})`, async ({ page }) => {
    await page.setViewportSize(size);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/erp/catalog");
    await expect(page.getByText("Кабель силовой ВВГнг 3×2,5").first()).toBeVisible();
    await expectNoViolations(page, "список позиций");
    await settledScreenshot(page, "list");
  });
}
