import { type Page, expect, test } from "@playwright/test";

import {
  confirmSend,
  loginAndWait,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";
import { expectNoViolations } from "./support/axe";

// OUT-B (OUTBOX): КП, счёт и договор уходят контрагенту только из общего окна «Отправка» — кому, как, от кого, язык, PDF.
// Путь «КП → счёт → договор» на MSW, 1440 и 390 px, axe WCAG 2.1 AA. Снимки — в E2E_SCREENSHOT_DIR (docs/screens/out-b).
const WIDTHS = [1440, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  await waitForMotionEnd(page);
  await settledScreenshot(page, name);
}

test.describe("Общее окно «Отправка»: КП → счёт → договор", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`КП, счёт и договор — каждый только через окно, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "director@demo.example");

      // 1. КП: окно с «Кому», «Как», «От кого», «Язык» и PDF; «Отмена» ничего не шлёт
      let decisions = 0;
      await page.route("**/eds/quotes/*/decision", async (route) => {
        decisions += 1;
        await route.continue();
      });
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      await page
        .getByRole("form", { name: "Одобрение КП" })
        .getByRole("button", { name: "Одобрить КП" })
        .click();
      const quote = page.getByRole("dialog");
      await expect(
        quote.getByText(/Отправить КП-2026\/115 \(версия \d+\) клиенту\?/),
      ).toBeVisible();
      await expect(quote.getByText("Демо Менеджеров")).toBeVisible();
      await expect(quote.getByText("Русский")).toBeVisible();
      await expect(quote.getByRole("button", { name: "Открыть PDF" })).toBeVisible();
      await expectNoViolations(page, `окно «Отправка»: КП, ${String(width)}`);
      await shot(page, "outbox-quote");
      await quote.getByRole("button", { name: "Отмена" }).click();
      await expect(quote).toHaveCount(0);
      expect(decisions).toBe(0);
    });

    test(`счёт: «Выставить счёт» открывает окно, без «Отправить» счёт остаётся черновиком, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, "/eds/payments?show=to_issue");
      await page.getByRole("link", { name: "Показать счёт СЧ-2026/143 в боковом окне" }).click();
      const form = page.getByRole("form", { name: "Выставить счёт" });
      await form.getByRole("button", { name: "Выставить счёт" }).click();

      const dialog = page.getByRole("dialog", { name: "Выставить и отправить счёт клиенту?" });
      await expect(dialog.getByText("Азамат Тестов")).toBeVisible();
      await expect(dialog.getByText("Почта, Кабинет")).toBeVisible();
      await expect(dialog.getByText("manager@demo.example, входящий ящик компании")).toBeVisible();
      await expect(dialog.getByText("Русский")).toBeVisible();
      await expectNoViolations(page, `окно «Отправка»: счёт, ${String(width)}`);
      await shot(page, "outbox-invoice");

      await dialog.getByRole("button", { name: "Отмена" }).click();
      await expect(dialog).toHaveCount(0);
      // «Отмена»: счёт остался черновиком — кнопка выставления на месте, «Отправить клиенту» нет
      await expect(form.getByRole("button", { name: "Выставить счёт" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Отправить клиенту" })).toHaveCount(0);

      await form.getByRole("button", { name: "Выставить счёт" }).click();
      await confirmSend(page);
      await expect(page.getByText("Счёт СЧ-2026/143 выставлен.").first()).toBeVisible();
    });

    test(`договор: «На согласование клиенту» открывает окно, ушёл только после «Отправить», ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "accountant@demo.example");
      await spaGoto(page, "/eds/projects/ПР-2026-111");
      const panel = page.getByRole("region", { name: "Документы проекта" });
      await panel.getByRole("button", { name: "На согласование клиенту" }).click();

      const dialog = page.getByRole("dialog", { name: /Отправить договор .* клиенту\?/ });
      await expect(dialog.getByText("Азамат Тестов")).toBeVisible();
      await expect(dialog.getByText("Почта, Кабинет")).toBeVisible();
      await expect(dialog.getByText("Демо Менеджеров")).toBeVisible();
      await expectNoViolations(page, `окно «Отправка»: договор, ${String(width)}`);
      await shot(page, "outbox-contract");
      await expect(panel.getByText(/Договор у контрагента\./)).toHaveCount(0);

      await confirmSend(page);
      await expect(panel.getByText(/Договор у контрагента\./)).toBeVisible();
    });
  }
});
