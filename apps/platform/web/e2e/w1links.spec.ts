import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";

// ФРОНТ-1.9 на MSW: объект называет себя номером в крошке, «Финансы» из строки счёта ведёт прямо к этому счёту,
// а поиск открывает сам документ — счёт своей карточкой, договор своей строкой в проекте.
const WIDTHS = [1512, 390];
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function axeClean(page: Page): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations.map((v) => v.id)).toEqual([]);
}

async function searchFor(page: Page, text: string) {
  const search = page.getByRole("combobox", { name: "Глобальный поиск" });
  await search.click();
  await search.fill(text);
  return page.getByRole("option", { name: new RegExp(text.replace(/[/]/g, "\\/")) });
}

for (const width of WIDTHS) {
  test.describe(`${String(width)} px`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "accountant@demo.example");
    });

    test("проект: номер в крошке, ссылка «Финансы» ведёт к этому счёту", async ({ page }) => {
      await spaGoto(page, PROJECT);
      // На телефоне крошек нет — название объекта в заголовке
      if (width > 600) {
        const crumbs = page.getByRole("navigation", { name: "Хлебные крошки" });
        await expect(crumbs.getByText("ПР-2026-097")).toBeVisible();
      }
      const link = page.getByRole("link", { name: "Финансы" }).first();
      await expect(link).toHaveAttribute("href", /\/eds\/payments\/4401\?panel=open&tab=payment$/);
      await link.scrollIntoViewIfNeeded();
      await shot(page, "project-finance-link");
      await axeClean(page);
    });

    test("поиск: счёт открывается своей карточкой, а не списком", async ({ page }) => {
      const hit = await searchFor(page, "СЧ-2026/142");
      await hit.click();
      await expect(page).toHaveURL(/\/eds\/payments\/142\?panel=open&tab=payment$/);
      await expect(page.getByRole("heading", { level: 1, name: /СЧ-2026\/142/ })).toBeVisible();
      await shot(page, "search-invoice");
      await axeClean(page);
    });

    test("поиск: договор открывается строкой в проекте, строка выделена", async ({ page }) => {
      const hit = await searchFor(page, "ДОГ-2026/091");
      await hit.click();
      await expect(page).toHaveURL(/\/eds\/projects\/.+\?focus=contract$/);
      const row = page.locator('[data-focused-row="true"]');
      await expect(row).toHaveCount(1);
      await expect(row).toContainText("ДОГ-2026/097");
      await shot(page, "search-contract");
      await axeClean(page);
    });

    test("КП: в крошке номер, а не идентификатор из адреса", async ({ page }) => {
      test.skip(width < 600, "на телефоне крошек нет");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      const crumbs = page.getByRole("navigation", { name: "Хлебные крошки" });
      await expect(crumbs.getByText("КП-2026/115")).toBeVisible();
      await shot(page, "quote-crumb");
    });
  });
}
