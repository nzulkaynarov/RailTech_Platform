import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

import { confirmDialog, loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// WAY-OUT-3 на MSW, 1512, 1280 и 390 px, axe: ссылку клиента отозвали — «Отправить повторно» (у КП в блоке ссылки, у счёта
// в строке документа) открывает окно «Отправка», после подтверждения ссылка снова действует. Уведомление открывает блок
// своего документа и не сдвигает шапку.
const WIDTHS = [1512, 1280, 390] as const;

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
      await expect(card.getByRole("button", { name: "Отправить повторно" })).toHaveCount(0);

      await card.getByRole("button", { name: "Отозвать ссылку" }).click();
      await confirmDialog(page);
      const again = card.getByRole("button", { name: "Отправить повторно" });
      await expect(again).toBeVisible();
      await card.scrollIntoViewIfNeeded();
      await check(page, "quote-revoked");

      await again.click();
      const window = page.getByRole("dialog", { name: /КП-2026\/113/ });
      await expect(window).toBeVisible();
      await check(page, "quote-outbox");
      await window.getByRole("button", { name: "Отправить", exact: true }).click();
      await expect(card.getByText("Ссылка действует", { exact: false })).toBeVisible();
      await expect(card.getByRole("button", { name: "Отправить повторно" })).toHaveCount(0);
    });

    test(`счёт проекта: отозвать и отправить ещё раз, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
      await expect(linkCards(page)).toHaveCount(3);
      const invoice = linkCards(page).nth(1);
      await invoice.getByRole("button", { name: "Отозвать ссылку" }).click();
      await confirmDialog(page);
      await expect(invoice.getByText("в строке документа выше", { exact: false })).toBeVisible();
      await expect(invoice.getByRole("button")).toHaveCount(0);
      const again = page.getByRole("button", { name: /^Отправить повторно счёт/ });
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

test.describe("WAY-OUT-3: заказ партнёру отправляют заново из блока ссылки", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`заказ: отозвать и отправить повторно, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "supply@demo.example");
      const order = `ЗП-${String(new Date().getFullYear())}-029`;
      await spaGoto(page, `/erp/stock/${encodeURIComponent(order)}`);
      const card = page
        .locator(".ant-card")
        .filter({ has: page.getByRole("heading", { name: "Ссылка партнёра в Кабинете" }) });
      // the seeded order is confirmed: a revoke writes the mock state, then the order is put back to «sent»
      await card.getByRole("button", { name: "Отозвать ссылку" }).click();
      await confirmDialog(page);
      await expect(card.getByText("Ссылка отозвана", { exact: false })).toBeVisible();
      await page.evaluate((number) => {
        const key = "rt-pf-mock-stock-v1";
        const state = JSON.parse(localStorage.getItem(key) ?? "{}") as {
          orders: { number: string; status: string }[];
        };
        for (const item of state.orders) if (item.number === number) item.status = "sent";
        localStorage.setItem(key, JSON.stringify(state));
      }, order);
      await page.reload();

      const again = card.getByRole("button", { name: "Отправить повторно" });
      await expect(again).toBeVisible();
      await card.scrollIntoViewIfNeeded();
      await check(page, "order-revoked");

      await again.click();
      await page.getByRole("button", { name: "Отправить письмо" }).click();
      await expect(again).toHaveCount(0);
    });
  }
});

test.describe("WAY-OUT-3: уведомление открывает блок своего документа", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`акт — третий блок проекта, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 700 });
      await loginAndWait(page, "accountant@demo.example");
      const header = page.locator("header").first();
      const before = await header.boundingBox();
      const act = encodeURIComponent("АКТ-2026/051");
      await spaGoto(
        page,
        `/eds/projects/${encodeURIComponent("ПР-2026-097")}?focus=client-link&doc=act:${act}`,
      );
      await expect(linkCards(page)).toHaveCount(3);
      await expect(linkCards(page).nth(2)).toBeInViewport({ ratio: 0.9 });
      expect(await header.boundingBox()).toEqual(before);
      await check(page, "focus-act");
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
