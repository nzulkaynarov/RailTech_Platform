import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// DAYS-FROM-ANSWER на MSW: срок и срок действия из ответа партнёра доезжают до подписи строки расчёта («· N дн.», без «0 дн.»)
// и до карточки КП («Цена партнёра действует до» — дата, не «не указано»); снимки 1512 и 390, axe без нарушений.
const NUMBER = "ЗВ-2026-097";
const WIDTHS = [
  [1512, 982],
  [390, 844],
] as const;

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

test("подпись цены партнёра в строке расчёта содержит срок в днях", async ({ page }) => {
  await loginAndWait(page, "supply@demo.example");
  for (const [width, height] of WIDTHS) {
    await page.setViewportSize({ width, height });
    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();
    const source = page.getByTestId("partner-source").filter({ hasText: /· \d+\sдн\./ });
    await expect(source.first()).toContainText("до 31.12.2026");
    await expect(page.getByTestId("partner-source").filter({ hasText: /\b0\sдн\./ })).toHaveCount(
      0,
    );
    await source.first().scrollIntoViewIfNeeded();
    await settledScreenshot(page, "calc-line-days");
    await expectNoViolations(page, `расчёт: срок в подписи цены партнёра, ${String(width)} px`);
  }
});

test("карточка КП показывает, до какой даты действует цена партнёра", async ({ page }) => {
  await loginAndWait(page, "director@demo.example");
  for (const [width, height] of WIDTHS) {
    await page.setViewportSize({ width, height });
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
    await expect(page.getByRole("heading", { level: 1, name: "КП-2026/115" })).toBeVisible();
    const internal = page.getByRole("region", { name: "Внутренние данные" });
    await expect(internal.getByText("Цена партнёра действует до")).toBeVisible();
    await expect(internal.getByText("15.12.2026")).toBeVisible();
    await internal.scrollIntoViewIfNeeded();
    await settledScreenshot(page, "quote-partner-until");
    await expectNoViolations(page, `карточка КП: цена партнёра до даты, ${String(width)} px`);
  }
});
