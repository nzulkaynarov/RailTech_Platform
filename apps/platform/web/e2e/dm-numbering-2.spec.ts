import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// DM-NUMBERING-2: «Нумерация» пишет в ERP — экран прежний, отказ по обозначению документооборота виден у поля (MSW).
const WIDTHS = [1512, 1280, 390] as const;

test.describe("DM-NUMBERING-2: нумерация пишется в одном месте", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`отказ по обозначению и сохранение на ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/company?tab=numbering");
      const memo = page.getByLabel("Служебная записка");
      await expect(memo).toHaveValue(/\S/);
      await settledScreenshot(page, `dm-numbering-2-${String(width)}`);

      await memo.fill("IN");
      await page.getByRole("button", { name: "Сохранить нумерацию" }).click();
      await expect(page.getByText("Такое обозначение уже у другого вида номера.")).toBeVisible();
      await expect(memo).toHaveAttribute("aria-invalid", "true");
      await memo.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `numbering refusal ${String(width)}`);
      await settledScreenshot(page, `dm-numbering-2-refusal-${String(width)}`);

      await memo.fill("SZ");
      await page.getByRole("button", { name: "Сохранить нумерацию" }).click();
      await expect(page.getByRole("button", { name: "Сохранить нумерацию" })).toHaveCount(0);
      await expect(memo).toHaveValue("SZ");
    });
  }
});
