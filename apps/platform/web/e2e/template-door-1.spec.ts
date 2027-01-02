import { appendFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, screenshot, spaGoto, waitForMotionEnd } from "./support/app";

// TEMPLATE-DOOR-1: утверждающий получает строку «Задач», открывает шаблон и решает; отправивший забирает шаблон, пока
// решения нет. Снимки 1512, 1280, 390, 1920 с axe — E2E_SCREENSHOT_DIR (docs/screens/template-door-1).
const WIDTHS = [1512, 1280, 390, 1920] as const;
const ROW = "Договор с клиентом · услуги";
const TASK = `Шаблон договора ждёт утверждения · ${ROW}`;

async function shot(page: Page, name: string): Promise<void> {
  await waitForMotionEnd(page);
  await screenshot(page, name);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (dir) {
    appendFileSync(
      `${dir}/axe-results.txt`,
      `${name} ${String(page.viewportSize()?.width)}: axe violations=${String(results.violations.length)}\n`,
    );
  }
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    name,
  ).toEqual([]);
}

for (const width of WIDTHS) {
  test.describe(`шаблон договора: решение и отзыв, ${String(width)}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 960 });
    });

    test("строка «Задач» открывает шаблон, «Утвердить» решает, строка уходит", async ({ page }) => {
      await loginAndWait(page, "lawyer@demo.example");
      const task = page.getByRole("link", { name: TASK }).first();
      await expect(task).toBeVisible();
      await task.scrollIntoViewIfNeeded();
      await shot(page, "queue-row");
      await page
        .getByRole("listitem")
        .filter({ hasText: TASK })
        .getByRole("link", { name: /^Утвердить/ })
        .click();
      // решающий читает образец там же, где решает (TEMPLATE-SAMPLE-1)
      const card = page.getByRole("dialog", { name: new RegExp(`^Образец: ${ROW}, ред`) });
      await expect(card.getByRole("button", { name: "Утвердить", exact: true })).toBeVisible();
      await shot(page, "approve-card");
      await card.getByRole("button", { name: "Утвердить", exact: true }).click();
      await expect(card.getByText("Утверждён", { exact: true })).toBeVisible();
      await card.getByRole("button", { name: "Закрыть окно" }).click();
      await expect(card).toBeHidden();
      await spaGoto(page, "/dashboard/queue");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await expect(page.getByText(TASK)).toHaveCount(0);
    });

    test("отправивший отзывает шаблон из карточки", async ({ page }) => {
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/templates?tab=contracts");
      await page.getByRole("button", { name: `Действия: ${ROW}` }).click();
      await expect(page.getByRole("menuitem", { name: "Отозвать с утверждения" })).toBeVisible();
      await shot(page, "recall-menu");
      await page.keyboard.press("Escape");
      await page.getByRole("button", { name: ROW, exact: true }).click();
      const card = page.getByRole("dialog", { name: new RegExp(ROW) });
      const recall = card.getByRole("button", { name: "Отозвать с утверждения" });
      await expect(recall).toBeVisible();
      await expect(card.getByRole("img", { name: /Образец|Договор/ }).first()).toBeVisible();
      await shot(page, "recall-card");
      await recall.click();
      await expect(card.getByText("Черновик", { exact: true })).toBeVisible();
      await expect(recall).toHaveCount(0);
    });
  });
}
