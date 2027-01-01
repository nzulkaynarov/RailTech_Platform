import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";

// LINKS-1 на MSW: каждая строка «Без ответственного» — ссылка, и одним нажатием открывается свой рабочий экран.
const DEAD = /Страница не найдена|Нет доступа|Документ не найден|не найден/;

test.describe("LINKS-1 · строки «Без ответственного»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1512, 1280, 390]) {
    test(`каждая строка открывает свой экран, ширина ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/dashboard/unowned");
      const heading = page.getByRole("heading", { level: 1, name: "Без ответственного" });
      await expect(heading).toBeVisible();
      await expect(page.getByRole("region").first()).toBeVisible();
      await settledScreenshot(page, "unowned-rows");

      const rows = page.locator(
        "main a[href^='/crm/'], main a[href^='/erp/'], main a[href^='/eds/']",
      );
      const targets = await rows.evaluateAll((links) =>
        links.map((a) => ({ href: a.getAttribute("href") ?? "", title: a.textContent })),
      );
      expect(targets).toHaveLength(11);

      for (const [index, target] of targets.entries()) {
        await spaGoto(page, "/dashboard/unowned");
        await page.locator(`main a[href="${target.href}"]`).click();
        await expect(heading).toHaveCount(0);
        await page.waitForLoadState("networkidle");
        await expect(page.locator(".ant-spin-spinning")).toHaveCount(0);
        await expect(page.getByText(DEAD), target.href).toHaveCount(0);
        if (target.href.startsWith("/eds/documents?")) {
          await expect(page.getByText(/Прошу согласовать закупку канцтоваров/)).toBeVisible();
        }
        await settledScreenshot(page, `row-${String(index + 1)}`);
      }
    });
  }
});
