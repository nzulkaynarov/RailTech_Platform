import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// REQ-WAITING на MSW, 1440 и 390 px, axe WCAG 2.1 AA: заявка в расчёте у других — менеджер видит, кто держит шаг и с каких
// пор, и нажимает «Напомнить»; повторно — только через час. Снимки — в E2E_SCREENSHOT_DIR (docs/screens/req-waiting).
const WIDTHS = [1440, 390] as const;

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

async function shot(page: Page, name: string, fullPage = true): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage });
}

const CALC = `/erp/calc/${encodeURIComponent("ЗВ-2026-097")}`;

test.describe("Сейчас ждём", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`менеджер видит, кто держит расчёт, и напоминает, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, CALC);

      const block = page.getByRole("region", { name: /Сейчас ждём/ });
      await expect(block).toBeVisible();
      await expect(block.getByText("Демо Снабженцев · товары")).toBeVisible();
      await expect(block.getByText("Демо Инженеров · услуги")).toBeVisible();
      await block.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `ждём ${String(width)}`);
      await shot(page, "waiting");

      await block.getByRole("button", { name: "Напомнить" }).click();
      await expect(block.getByText(/Напоминали/)).toBeVisible();
      await expect(block.getByRole("button", { name: "Напомнить" })).toBeDisabled();
      await expect(block.getByText(/Снова можно в \d\d:\d\d/)).toBeVisible();
      await expectNoViolations(page, `напомнили ${String(width)}`);
      await shot(page, "waiting-reminded");
    });
  }
});
