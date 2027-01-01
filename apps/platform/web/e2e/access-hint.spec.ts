import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot as shot, spaGoto, waitForMotionEnd } from "./support/app";

// ACCESS-HINT: отказ «нет права» называет тех, кто может это сделать (держателей раздела), а не тех, кто выдаёт возможности.
// MSW, 1440 и 390, axe; снимки — в E2E_SCREENSHOT_DIR (docs/screens/access-hint).
const WIDTHS = [1440, 390] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-097")}`;

async function noViolations(page: Page, context: string): Promise<void> {
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    context,
  ).toEqual([]);
}

test.describe("Кто может это сделать", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`счёт: отказ называет бухгалтера, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, PROJECT);
      const docs = page.getByRole("region", { name: "Документы проекта" });
      const denied = docs.locator(".pf-signing-denied");
      await expect(denied.first()).toBeVisible();
      // причина написана один раз под счетами, кнопка ссылается на неё через `aria-describedby`
      await expect(denied.first()).toHaveAccessibleDescription(
        /^У вас нет возможности работать со счетами\. Это могут: .*Бухгалтер.*\.$/,
      );
      await expect(denied.first()).not.toHaveAccessibleDescription(/Её выдают|Выдают/);
      await denied.first().focus();
      await expect(page.getByRole("tooltip")).toContainText("Это могут:");
      await noViolations(page, `счёт: отказ ${String(width)}`);
      await shot(page, "invoice-denied");
    });

    test(`закрытый раздел: «Это могут: …», ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/admin/org");
      const line = page.getByText(/Это могут: /);
      await expect(line).toContainText("Демо Директоров");
      // администратор Платформы по имени не назван (ACCESS-HINT)
      await expect(line).not.toContainText("Демо Админов");
      // отказанный сам в списке «кто может» не назван (на сервере он тут не держит раздел, а отказ — именно ему)
      await expect(line).not.toContainText("Демо Менеджеров");
      await noViolations(page, `нет доступа ${String(width)}`);
      await shot(page, "section-denied");
    });
  }
});
