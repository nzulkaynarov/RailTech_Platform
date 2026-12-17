import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// RESP-2: «Служебная учётная запись» в карточке сотрудника — признак общий для трёх систем; отметка и подсказка, axe, снимки.
const WIDTHS = [1440, 390] as const;
const PERSON = '[data-testid="cap-page"]';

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

test("карточка сотрудника: «Служебная учётная запись» с подсказкой, ставится и снимается; axe 0 на 1440 и 390", async ({
  page,
}) => {
  await loginAndWait(page, "admin@demo.example");
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await spaGoto(page, "/admin/org/u-demo-supply");
    const panel = page.locator(PERSON);
    const box = panel.getByRole("checkbox", { name: "Служебная учётная запись" });
    await expect(box).toBeVisible();
    await expect(panel.getByText(/Не предлагается как человек/)).toBeVisible();
    if (width === 1440) {
      await box.click();
      await expect(box).toBeChecked();
    }
    await box.scrollIntoViewIfNeeded();
    await settledScreenshot(page, `service-account-${String(width)}`);
    await expectNoViolations(page, `карточка сотрудника, ${String(width)} px`);
    if (width === 1440) {
      await box.click();
      await expect(box).not.toBeChecked();
    }
  }
});
