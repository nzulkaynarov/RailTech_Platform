import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { confirmDialog, loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// WAY-OUT-3 на MSW, 1440 и 390 px, axe: ссылку клиента отозвали — в блоке «Ссылка клиента на документ» стоит «Отправить
// ещё раз», она открывает окно «Отправка», после подтверждения ссылка снова действует. КП и счёт проекта.
const WIDTHS = [1440, 390] as const;

async function check(page: Page, name: string): Promise<void> {
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await waitForMotionEnd(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
    name,
  ).toEqual([]);
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
}

const linkCards = (page: Page) =>
  page
    .locator(".ant-card")
    .filter({ has: page.getByRole("heading", { name: "Ссылка клиента на документ" }) });

test.describe("WAY-OUT-3: отозванную ссылку отправляют заново из её блока", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`КП: отозвать и отправить ещё раз, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/113")}?focus=client-link`);
      const card = linkCards(page);
      await expect(card).toBeInViewport();
      await expect(card.getByRole("button", { name: "Отправить ещё раз" })).toHaveCount(0);

      await card.getByRole("button", { name: "Отозвать ссылку" }).click();
      await confirmDialog(page);
      const again = card.getByRole("button", { name: "Отправить ещё раз" });
      await expect(again).toBeVisible();
      await card.scrollIntoViewIfNeeded();
      await check(page, "quote-revoked");

      await again.click();
      const window = page.getByRole("dialog", { name: /КП-2026\/113/ });
      await expect(window).toBeVisible();
      await check(page, "quote-outbox");
      await window.getByRole("button", { name: "Отправить", exact: true }).click();
      await expect(card.getByText("Ссылка действует", { exact: false })).toBeVisible();
      await expect(card.getByRole("button", { name: "Отправить ещё раз" })).toHaveCount(0);
    });

    test(`счёт проекта: отозвать и отправить ещё раз, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
      await expect(linkCards(page)).toHaveCount(3);
      const invoice = linkCards(page).nth(1);
      await invoice.getByRole("button", { name: "Отозвать ссылку" }).click();
      await confirmDialog(page);
      const again = invoice.getByRole("button", { name: "Отправить ещё раз" });
      await expect(again).toBeVisible();
      await invoice.scrollIntoViewIfNeeded();
      await check(page, "invoice-revoked");

      await again.click();
      const window = page.getByRole("dialog");
      await expect(window).toBeVisible();
      await window.getByRole("button", { name: /^Отправить/ }).click();
      await expect(invoice.getByText("Ссылка действует", { exact: false })).toBeVisible();
    });
  }
});

test.describe("WAY-OUT-3: отказ в разборе импорта называет, кто разбирает", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`карточка своего импорта и окно разбора, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.addInitScript(() => {
        sessionStorage.setItem("rt.mock.import-reviewers", "Вера Расчётова");
      });
      await loginAndWait(page, "registrar@demo.example");
      await spaGoto(page, "/eds/imports");
      await page.getByRole("link", { name: /Открыть импорт IMP-\d+-0144/ }).click();
      await expect(page.getByTestId("import-review-by")).toHaveText(
        "Разобрать могут: Вера Расчётова.",
      );
      await check(page, "import-card");
      await spaGoto(page, "/eds/imports?review=c0000000-0000-4000-8000-000000000144");
      await expect(page.getByText("Разобрать могут: Вера Расчётова.")).toBeVisible();
      await check(page, "import-refusal");
    });
  }
});
