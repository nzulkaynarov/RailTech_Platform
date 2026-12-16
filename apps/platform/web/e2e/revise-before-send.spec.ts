import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// REVISE-BEFORE-SEND на MSW, 1440 и 390 px, axe WCAG 2.1 AA: КП одобрено директором и не отправлено —
// «Исправить» одним нажатием; после — расчёт заявки, а карточка больше не предлагает правку.
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/revise-before-send), если он задан.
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

const READY_QUOTE = `/eds/drafts/${encodeURIComponent("КП-2026/122")}`;

test.describe("Исправить до отправки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`менеджер исправляет одобренное КП до отправки, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, READY_QUOTE);

      const button = page.getByRole("button", { name: "Исправить", exact: true });
      await expect(button).toBeVisible();
      await button.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `КП одобрено ${String(width)}`);
      await shot(page, "revise-before-send-card");

      // одно нажатие, без окна подтверждения: КП ещё наше
      await button.click();
      await expect(page).toHaveURL(/\/erp\/calc\//);
      // как у настоящего сервера: ответ — черновик версии 2, а не прежняя версия
      await expect(page.getByText("Открыт черновик версии 2").first()).toBeVisible();
      await shot(page, "revise-before-send-calc");

      await page.goBack();
      await expect(page).toHaveURL(/\/eds\/drafts\//);
      await expect(page.getByRole("button", { name: "Исправить", exact: true })).toHaveCount(0);
      // старая версия: «Заменена версией 2», а не «Закрыто с заявкой»; из баннера — в расчёт заявки
      await expect(page.getByText("Заменена версией 2").first()).toBeVisible();
      await expect(page.getByText("Закрыто с заявкой")).toHaveCount(0);
      await expect(page.getByRole("link", { name: "Открыть расчёт версии 2" })).toBeVisible();
      await expectNoViolations(page, `после правки ${String(width)}`);
      await shot(page, "revise-before-send-done");
    });
  }
});
