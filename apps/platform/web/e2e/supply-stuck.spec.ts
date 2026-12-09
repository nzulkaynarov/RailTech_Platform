import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SUPPLY-STUCK на MSW, 1440 и 390 px, axe WCAG 2.1 AA: в «Исполнении» проекта ПР-2026-098 две позиции без склада, резерва
// и заказа партнёру. Снабженец видит «Не хватает» с кнопкой «Заказать у партнёра»; менеджер, который ведёт проект, —
// «это делает: …» и «Отметки ставит: …». Снимки — в E2E_SCREENSHOT_DIR (docs/screens/supply-stuck), если он задан.
const WIDTHS = [1440, 390] as const;
const PROJECT = `/eds/projects/${encodeURIComponent("ПР-2026-098")}`;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await waitForMotionEnd(page);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

async function scrollTo(target: Locator): Promise<void> {
  await expect(async () => {
    await target.scrollIntoViewIfNeeded({ timeout: 2000 });
  }).toPass({ timeout: 10_000 });
}

test.describe("SUPPLY-STUCK: что держит проект и кто ставит отметки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`снабженец: «Не хватает» с действием, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, PROJECT);
      const card = page.locator(".ant-card", {
        has: page.getByRole("heading", { name: "Исполнение" }),
      });
      const block = card.getByTestId("project-missing-items");
      await expect(block).toContainText("Подшипник 6205 · 20 шт.");
      await expect(block).toContainText("Кабель ВВГ 3x2.5 · 150 м");
      await expect(block.getByRole("link", { name: "Заказать у партнёра" })).toHaveCount(2);
      await scrollTo(card);
      await expectNoViolations(page, `исполнение, снабженец ${String(width)}`);
      await shot(page, "supply-missing");
    });

    test(`менеджер: «это делает» и «Отметки ставит», ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, PROJECT);
      const card = page.locator(".ant-card", {
        has: page.getByRole("heading", { name: "Исполнение" }),
      });
      await expect(card.getByTestId("project-missing-items")).toContainText(
        "это делает: Демо Складов",
      );
      await expect(card.getByTestId("project-marks-by")).toContainText(
        "Отметки ставит: Демо Складов",
      );
      await expect(card.getByRole("link", { name: "Заказать у партнёра" })).toHaveCount(0);
      await scrollTo(card);
      await expectNoViolations(page, `исполнение, менеджер ${String(width)}`);
      await shot(page, "supply-manager");
    });
  }
});
