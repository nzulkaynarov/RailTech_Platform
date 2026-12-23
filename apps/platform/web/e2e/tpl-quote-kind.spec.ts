import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { pickRowAction } from "./support/rowActions";

// TEMPLATES-QUOTE-KIND на MSW, 1440 и 390 px, axe WCAG 2.1 AA: вид «КП» в редакторе шаблонов (текст на трёх языках и
// параметры листа) и правка сопроводительного текста в условиях самого КП. Снимки — в E2E_SCREENSHOT_DIR.
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.mouse.move(0, 0);
  await waitForMotionEnd(page);
  await page.waitForTimeout(500);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("Вид шаблона «КП»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`редактор: текст по языкам и параметры листа, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 960 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/templates?tab=documents");
      await page.getByRole("button", { name: "Создать шаблон" }).first().click();
      const editor = page.getByRole("region", { name: "Новый шаблон документа" });
      await editor.getByLabel("Название").fill("КП: вступление");
      await editor.locator(".ant-select-selector").first().click();
      await page.locator(".ant-select-item-option", { hasText: "КП" }).click();

      await expect(editor.getByText("Сопроводительный текст КП")).toBeVisible();
      await expect(editor.getByLabel("Текст, RU")).toContainText("благодарит Вас");
      await expect(editor.getByRole("button", { name: "Скачать Word" })).toHaveCount(0);
      await editor.locator(".ant-segmented-item", { hasText: "UZ" }).click();
      await expect(editor.getByLabel("Текст, UZ")).toContainText("minnatdorçilik");
      await editor.locator(".ant-segmented-item", { hasText: "EN" }).click();
      await expect(editor.getByLabel("Текст, EN")).toContainText("thanks you");
      await editor.getByRole("checkbox", { name: "Строка подписи и места печати" }).check();
      await expect(
        editor.getByRole("img", { name: /Образец документа по шаблону/ }).first(),
      ).toBeVisible();
      await shot(page, "template-kind");
      await expectNoViolations(page, `вид «КП» ${String(width)}`);

      await editor.getByRole("button", { name: "Сохранить" }).click();
      // таблица на компьютере, карточка на телефоне: кнопка действий есть в обоих видах
      await expect(page.getByRole("button", { name: "Действия: КП: вступление" })).toBeVisible();
      await pickRowAction(page, "КП: вступление", "Изменить");
      await expect(
        page.getByRole("checkbox", { name: "Строка подписи и места печати" }),
      ).toBeChecked();
    });

    test(`расчёт: текст КП правится только в этом КП, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}`);
      const card = page.locator(".ant-card").filter({
        has: page.getByRole("heading", { level: 2, name: "Условия КП" }),
      });
      await expect(card.getByText("по шаблону компании")).toBeVisible();
      await card.getByRole("button", { name: "Изменить" }).click();
      const form = page.getByRole("region", { name: "Условия КП" });
      const text = form.getByLabel("Сопроводительный текст, RU");
      await expect(text).toContainText("благодарит Вас");
      await text.fill("Направляем предложение по Вашему запросу.");
      await shot(page, "calc-cover-text");
      await expectNoViolations(page, `текст КП в условиях ${String(width)}`);
      await form.getByRole("button", { name: "Сохранить" }).click();
      await expect(form).toBeHidden();
      await expect(card.getByText("правлен в этом КП: RU")).toBeVisible();
      await shot(page, "calc-cover-edited");
    });
  }
});
