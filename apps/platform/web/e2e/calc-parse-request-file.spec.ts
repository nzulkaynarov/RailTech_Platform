import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// CALC-PARSE-REQUEST-FILE: в окне «Разбор заявки» сверху — файл, приложенный к заявке; «Разобрать» берёт его по номеру,
// без повторной загрузки. 1440 и 390 px, axe (WCAG 2.1 AA).
const WIDTHS = [1440, 390];

for (const width of WIDTHS) {
  test(`окно «Разбор заявки» с файлом заявки, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}?parse=1`);
    const dialog = page.getByRole("dialog", { name: "Разбор заявки" });
    const files = dialog.getByRole("list", { name: "Файлы заявки" });
    await expect(files.getByText(/spec\.pdf/)).toBeVisible();
    await files.getByRole("button", { name: "Разобрать файл spec.pdf" }).click();
    await expect(dialog.getByText(/в архив «Импорт» не записывается/)).toBeVisible();
    await expect(dialog.getByText("Обследование насосного агрегата · 6 шт.")).toBeVisible();
    await waitForMotionEnd(page);
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir)
      await page.screenshot({
        path: `${dir}/calc-parse-request-file-${String(width)}.png`,
        fullPage: true,
      });
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(results.violations.map((v) => v.id)).toEqual([]);
    const overflow = await page.evaluate(
      "document.documentElement.scrollWidth > document.documentElement.clientWidth",
    );
    expect(overflow).toBe(false);
  });
}
