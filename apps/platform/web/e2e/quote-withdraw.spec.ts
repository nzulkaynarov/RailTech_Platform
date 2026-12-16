import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// QUOTE-WITHDRAW-REVISE на MSW, 1440 и 390 px, axe WCAG 2.1 AA: отправленное КП, которое ждёт решения клиента, —
// «Отозвать и исправить» с причиной; после — расчёт заявки, а карточка КП называет версию «Отозвано нами».
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/quote-withdraw), если он задан.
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

const SENT_QUOTE = `/eds/drafts/${encodeURIComponent("КП-2026/113")}`;

test.describe("Отозвать и исправить", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`менеджер отзывает отправленное КП, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, SENT_QUOTE);

      const card = page.locator(".ant-card", {
        has: page.getByRole("heading", { name: "Решение клиента" }),
      });
      await expect(card.getByText("Ждёт решения клиента.")).toBeVisible();
      await card.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `КП ждёт решения ${String(width)}`);
      await shot(page, "quote-withdraw-card");

      await card.getByRole("button", { name: "Отозвать и исправить" }).click();
      const dialog = page.getByRole("dialog", { name: "Отозвать КП" });
      await expect(dialog).toBeVisible();
      await dialog.getByRole("button", { name: "Отозвать" }).click();
      await expect(dialog.getByText("Укажите причину")).toBeVisible();
      await dialog.getByLabel("Причина").fill("Ошибка в цене второй позиции");
      await expectNoViolations(page, `окно отзыва ${String(width)}`);
      await shot(page, "quote-withdraw-dialog", false);

      await dialog.getByRole("button", { name: "Отозвать" }).click();
      await expect(page).toHaveURL(/\/erp\/calc\//);
      await expect(page.getByText("КП отозвано: открыт черновик версии 2").first()).toBeVisible();

      await page.goBack();
      await expect(page).toHaveURL(/\/eds\/drafts\//);
      await expect(card.getByText(/^Отозвано нами\./)).toBeVisible();
      // на настоящем сервере у отозванного КП нет «заменено версией»: версия 2 — черновик в расчёте, не КП
      await expect(page.getByText("Заменена версией 2")).toHaveCount(0);
      await expect(card.getByText("Причина: Ошибка в цене второй позиции")).toBeVisible();
      await expect(card.getByRole("button", { name: "Отозвать и исправить" })).toHaveCount(0);
      await card.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `КП отозвано ${String(width)}`);
      await shot(page, "quote-withdraw-done");
    });
  }
});
