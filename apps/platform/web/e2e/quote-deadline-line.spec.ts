import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// Панель одобрения КП: строка срока клиента — одна честная фраза («просрочен на N дн.»), без «— — просрочен».
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/quotepdf), если он задан.
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("КП: строка срока клиента на одобрении", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`директор видит «просрочен на N дн.», ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(
        page,
        `/eds/drafts/${encodeURIComponent("КП-2026/117")}?panel=open&tab=approve`,
      );

      const form = page.getByRole("form", { name: "Одобрение КП" });
      await expect(form).toBeVisible();
      const checklist = form.getByRole("list", { name: "Чек-лист одобрения" });
      await expect(
        checklist.getByText(/Срок клиента просрочен на 2\sдня · до 26\.10\.2026/),
      ).toBeVisible();
      await expect(form.getByText("— — просрочен")).toHaveCount(0);
      await waitForMotionEnd(page);
      const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      expect(results.violations.map((v) => v.id)).toEqual([]);
      await shot(page, "approval-deadline-line");
    });
  }
});
