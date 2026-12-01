import { appendFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, screenshot, spaGoto, waitForMotionEnd } from "./support/app";
import { pickRowAction } from "./support/rowActions";

// CT-TPL-PREVIEW: образец шаблона договора — строкой списка и пунктом «Открыть», в общем просмотрщике.
// Снимки 1512 и 390 с axe — E2E_SCREENSHOT_DIR (docs/screens/cttpl).
const WIDTHS = [1512, 390] as const;
const ROW = "Договор с клиентом · поставка";

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (dir) {
    appendFileSync(
      `${dir}/axe-results.txt`,
      `${context}: axe violations=${String(results.violations.length)}\n`,
    );
  }
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

for (const width of WIDTHS) {
  test.describe(`образец шаблона договора, ${String(width)}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 960 });
      await loginAndWait(page, "admin@demo.example");
    });

    test("строка и «Открыть» показывают PDF образца, язык переключается", async ({ page }) => {
      await spaGoto(page, "/admin/templates?tab=contracts");
      await page.getByRole("button", { name: ROW, exact: true }).click();
      const dialog = page.getByRole("dialog", { name: new RegExp(`Образец: ${ROW}`) });
      await expect(dialog).toBeVisible();
      await expect(dialog.getByRole("img", { name: /Образец|Договор/ }).first()).toBeVisible();
      await page.waitForTimeout(500);
      await screenshot(page, "contract-template-sample");
      await expectNoViolations(page, `sample ${String(width)}`);
      await dialog.locator(".ant-segmented-item-label", { hasText: "EN" }).click();
      await expect(dialog.getByRole("button", { name: "Скачать", exact: true })).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
      await pickRowAction(page, ROW, "Открыть");
      await expect(dialog).toBeVisible();
      await page.keyboard.press("Escape");
      await pickRowAction(page, ROW, "Скачать Word");
    });
  });
}
