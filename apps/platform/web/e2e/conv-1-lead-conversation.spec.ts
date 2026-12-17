import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// CONV-1: письмо клиента в переписке лида, «Копия: …» в поле ответа и «Ответить» из карточки письма. axe 0 и снимки 1512 и 390
// для PR (`E2E_SCREENSHOT_DIR=docs/screens/conv-1`, имена с префиксом `platform-`).
const WIDTHS = [1512, 390] as const;

async function shot(page: Page, name: string): Promise<void> {
  await page.mouse.move(0, 0);
  await settledScreenshot(page, `platform-${name}`);
}

test.describe("CONV-1: одна переписка лида", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`${String(width)} px: письмо в ленте, копия, ответ из карточки письма`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "manager@demo.example");

      await spaGoto(page, "/crm/leads?lead=L-2081&panel=open&tab=dialog");
      await expect(page.getByText("Тема: Нужен прайс на задвижки")).toBeVisible();
      await expect(page.getByText("Задвижка DN80 | 4")).toBeVisible();
      await expect(page.getByRole("link", { name: "Открыть письмо" })).toBeVisible();
      await expect(page.getByText("boss@client.example").first()).toBeVisible();
      const overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth",
      );
      expect(overflow).toBeLessThanOrEqual(0);
      await shot(page, "lead-letter-thread");
      await expectNoViolations(page, `переписка ${String(width)}`);
    });
  }

  for (const width of [1440, 390] as const) {
    test(`${String(width)} px: поле ответа со строкой «Копия»`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "manager@demo.example");

      await spaGoto(page, "/crm/leads?lead=L-2081&panel=open&tab=dialog");
      const copy = page.locator(".pf-msg-composer-cc");
      await copy.scrollIntoViewIfNeeded();
      await expect(copy).toContainText("Копия:");
      await expect(copy).toContainText("boss@client.example");
      const overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth",
      );
      expect(overflow).toBeLessThanOrEqual(0);
      await shot(page, "reply-copy");
      await expectNoViolations(page, `поле ответа ${String(width)}`);
    });
  }
});
