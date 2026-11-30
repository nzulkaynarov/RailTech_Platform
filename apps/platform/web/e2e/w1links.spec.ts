import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";

// ФРОНТ-1.9 на MSW: открытый проект называет себя номером в крошке, а «Финансы» из строки счёта ведёт прямо к этому счёту.
const WIDTHS = [1440, 390];
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

for (const width of WIDTHS) {
  test(`проект: номер в крошке, ссылка на счёт, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, PROJECT);

    // На телефоне крошек нет — название объекта в заголовке
    if (width > 600) {
      const crumbs = page.getByRole("navigation", { name: "Хлебные крошки" });
      await expect(crumbs.getByText("ПР-2026-097")).toBeVisible();
    }
    const link = page.getByRole("link", { name: "Финансы" }).first();
    await expect(link).toHaveAttribute("href", /\/eds\/payments\/4401\?panel=open&tab=payment$/);
    await shot(page, `project-${String(width)}`);

    await waitForMotionEnd(page);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(results.violations.map((v) => v.id)).toEqual([]);
  });
}
