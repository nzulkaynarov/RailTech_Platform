import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// RESP-3b на MSW: плитка «Без ответственного» на Главной, страница с группами по человеку и «Передать всё»,
// окно отключения с выбором «Кому передать». axe 0 и снимки 1440 и 390 (`E2E_SCREENSHOT_DIR` → docs/screens/resp-3b/).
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

async function shoot(page: Page, name: string): Promise<void> {
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await expectNoViolations(page, `${name} ${String(width)}`);
    await settledScreenshot(page, name);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

test.describe("RESP-3b · Без ответственного", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("плитка на Главной, группы по человеку, «Передать всё» одним действием", async ({
    page,
  }) => {
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, "/dashboard/queue");
    const tile = page.getByRole("link", { name: /Без ответственного/ });
    await expect(tile).toContainText("3 лида");
    await shoot(page, "unowned-home-tile");

    await tile.click();
    await expect(page.getByRole("heading", { level: 1, name: "Без ответственного" })).toBeVisible();
    const group = page.getByRole("region", { name: /^Рустам Ушедший/ });
    await expect(group.getByText("Демо Менеджеров")).toBeVisible();
    await shoot(page, "unowned-page");

    await group.getByRole("button", { name: "Передать всё" }).click();
    await expect(page.getByRole("region", { name: /^Рустам Ушедший/ })).toHaveCount(0);
    await shoot(page, "unowned-handed");

    await expect(page.getByRole("region", { name: /^Лейла Бывшая/ })).toBeVisible();
  });

  test("окно отключения: «Кому передать» есть сразу, с пояснением", async ({ page }) => {
    await loginAndWait(page, "admin@demo.example");
    await spaGoto(page, "/admin/org?view=list");
    await page.getByRole("link", { name: "Открыть карточку: Демо Бухгалтеров" }).click();
    const panel = page.locator('[data-testid="cap-page"]');
    await panel.getByRole("button", { name: "Отключить сотрудника" }).click();
    await expect(panel.getByText("Кому передать дела")).toBeVisible();
    await expect(panel.getByRole("note")).toBeVisible();
    await shoot(page, "unowned-disable");
  });
});
