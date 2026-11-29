import AxeBuilder from "@axe-core/playwright";
import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { chooseOption, pickFiles } from "./support/fields";

// КЛИЕНТ-ЗА-1 на MSW, 1512 и 390 px, axe WCAG 2.1 AA: у клиента нет почты, Telegram и кабинета — менеджер передаёт КП
// клиенту вне системы («Передано клиенту»: как, кому, когда, файл), после чего работает «Клиент принял / отклонил».
// Снимки — в E2E_SCREENSHOT_DIR (docs/screens/client1), если он задан.
const WIDTHS = [1512, 390] as const;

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

async function scrollTo(target: Locator): Promise<void> {
  await expect(async () => {
    await target.scrollIntoViewIfNeeded({ timeout: 2000 });
  }).toPass({ timeout: 10_000 });
}

const QUOTE = `/eds/drafts/${encodeURIComponent("КП-2026/119")}`;

test.describe("КЛИЕНТ-ЗА-1: КП передано клиенту вне системы", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`клиент без каналов: «Передано клиенту», ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, QUOTE);

      const card = page.locator(".ant-card", {
        has: page.getByRole("heading", { name: "Отправка клиенту" }),
      });
      const open = card.getByRole("button", { name: "Передано клиенту" });
      await expect(open).toBeVisible();
      await expect(card.getByRole("button", { name: /Отправить/ })).toHaveCount(0);
      await scrollTo(card);
      await expectNoViolations(page, `шаг отправки без каналов ${String(width)}`);
      await shot(page, "client1-send-step");

      await open.click();
      const dialog = page.getByRole("dialog", { name: "Передано клиенту" });
      await expect(dialog).toBeVisible();
      await chooseOption(dialog.getByLabel("Как"), "На бумаге");
      await dialog.getByLabel("Кому").fill("Каримов А.");
      await dialog.getByLabel("Пометка").fill("Отдал в приёмной");
      await pickFiles(dialog.getByLabel("Файл"), {
        name: "scan.pdf",
        mimeType: "application/pdf",
        buffer: Buffer.from("%PDF-1.4 demo scan"),
      });
      await expect(dialog.getByText("scan.pdf")).toBeVisible();
      await expectNoViolations(page, `окно «Передано клиенту» ${String(width)}`);
      await shot(page, "client1-dialog", false);

      await dialog.getByRole("button", { name: "Записать" }).click();
      await expect(dialog).toHaveCount(0);
      await expect(card.getByText("КП передано клиенту.")).toHaveCount(0);
      await expect(page.getByText("Отправлено", { exact: true })).toBeVisible();
      await expect(page.getByText("Одобрено", { exact: true })).toHaveCount(0);
      await expect(card.getByText(/^Передано клиенту: на бумаге, Каримов А\., /)).toBeVisible();
      await expect(card.getByRole("link", { name: "Файл: scan.pdf" })).toBeVisible();
      await expect(card.getByRole("button", { name: "Передано клиенту" })).toHaveCount(0);
      const decision = page.locator(".ant-card", {
        has: page.getByRole("heading", { name: "Решение клиента" }),
      });
      await expect(decision.getByRole("button", { name: "Клиент принял" })).toBeVisible();
      await scrollTo(card);
      await expectNoViolations(page, `КП после «Передано» ${String(width)}`);
      await shot(page, "client1-card-handed-over");
    });
  }
});
