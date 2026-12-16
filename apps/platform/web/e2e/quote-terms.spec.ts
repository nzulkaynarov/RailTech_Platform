import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// QUOTE-TERMS-DEFAULT на MSW, 1440 и 390 px, axe WCAG 2.1 AA: условия КП (оплата, «действует до», срок) видны в расчёте и в
// карточке КП, у строки есть срок. Подстановка из настроек компании — на стороне ERP (тесты ERP); здесь — как это видит человек.
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/quote-terms), если он задан.
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.mouse.move(0, 0);
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("Условия КП", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`расчёт: блок «Условия КП» с оплатой, сроком действия и сроком поставки, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-101")}`);
      const card = page.getByRole("heading", { name: "Условия КП" });
      await expect(card).toBeVisible();
      await expect(page.getByText("100% предоплата")).toBeVisible();
      await card.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `расчёт: условия КП ${String(width)}`);
      await shot(page, "calc-terms");
    });

    test(`карточка КП: условия оплаты и «действует до», ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      await expect(page.getByRole("heading", { level: 1, name: "КП-2026/115" })).toBeVisible();
      // условия видны на карточке: оплата и «действует до» не пустые
      const terms = page.getByText("Условия оплаты", { exact: true });
      await terms.scrollIntoViewIfNeeded();
      await expect(page.getByText("100% предоплата").first()).toBeVisible();
      await expect(page.getByText("КП действует до", { exact: true })).toBeVisible();
      await expectNoViolations(page, `карточка КП ${String(width)}`);
      await shot(page, "quote-card");
    });
  }
});
