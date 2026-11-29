import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// РАСЧ-3 (3) на MSW: порог маржи — по марже сделки после всех расходов. Итог расчёта ЗВ-2026-097: маржа строк 13,2 %
// выше порога 12 % (он же в шапке), маржа сделки со статьёй 11,9 % — ниже; карточка КП-2026/116: 14,96 %, а не «15 %», рядом с порогом 15 %.
// Снимки 1512×982 и 390 (E2E_SCREENSHOT_DIR), axe WCAG 2.1 AA.
const NUMBER = "ЗВ-2026-097";

async function expectNoViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

test.describe("Маржа сделки ниже порога @mobile", () => {
  test("итог расчёта: 11,9 % ниже порога 12 % при марже строк выше него", async ({
    page,
    isMobile,
  }) => {
    if (!isMobile) await page.setViewportSize({ width: 1512, height: 982 });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();
    const warning = page.getByText(/Маржа сделки 11,9 % ниже порога 12 %/);
    await expect(warning).toBeVisible();
    await warning.scrollIntoViewIfNeeded();
    await page.mouse.wheel(0, -160);
    await settledScreenshot(page, "calc-deal-margin");
    await expectNoViolations(page, "расчёт: маржа сделки ниже порога");
  });

  test("карточка КП: 14,96 % рядом с порогом 15 %", async ({ page, isMobile }) => {
    if (!isMobile) await page.setViewportSize({ width: 1512, height: 982 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/116")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/116" })).toBeVisible();
    await expect(page.getByText("Маржа сделки").first()).toBeVisible();
    await expect(page.getByText(/14,96 %/).first()).toBeVisible();
    await settledScreenshot(page, "quote-deal-margin");
    await expectNoViolations(page, "карточка КП: маржа сделки ниже порога");
  });

  test("карточка КП до РАСЧ-3 (3): «Маржа строк»", async ({ page, isMobile }) => {
    if (!isMobile) await page.setViewportSize({ width: 1512, height: 982 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/117")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/117" })).toBeVisible();
    await expect(page.getByText("Маржа строк")).toBeVisible();
    await expect(page.getByText("Маржа сделки")).toHaveCount(0);
    await settledScreenshot(page, "quote-line-margin-old");
  });
});
