import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// WAY-TAILS-1: действия по счёту — ответ сервера. Кому кнопка не положена, тому названо, кто это делает.
// MSW; снимки 1512/1920/390 и axe — docs/screens/way-tails-1/.
const WIDTHS = [1512, 1920, 390] as const;
const ORDER = `/erp/stock/${encodeURIComponent(`ЗП-${String(new Date().getFullYear())}-028`)}`;
const QUOTE = `/eds/drafts/${encodeURIComponent("КП-2026/113")}`;
const NUMBER = "ПР-2026-097";

for (const width of WIDTHS) {
  test(`проект: раздел открыт, а счёт отправляет не он — сказано кто, ${String(width)} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/projects/${encodeURIComponent(NUMBER)}`);
    const why = page.getByTestId("signing-why").first();
    await why.scrollIntoViewIfNeeded();
    await expect(why).toHaveText(/^У вас нет возможности работать со счетами\. Это могут: .+\.$/);
    await expect(page.getByRole("button", { name: "Выставить счёт…" })).toHaveCount(0);
    await settledScreenshot(page, "project-invoice-who");
    await expectNoViolations(page, "проект: кто отправляет счёт");
  });
}

for (const width of WIDTHS) {
  test(`панель счёта: кто отправляет и подтверждает, ${String(width)} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, "/eds/payments/146");
    const why = page.getByTestId("invoice-send-who");
    await why.scrollIntoViewIfNeeded();
    await expect(why).toBeVisible();
    await settledScreenshot(page, "invoice-panel");
    await expectNoViolations(page, "панель счёта");
  });

  test(`карточка заказа партнёру: номера заявок и проектов, ${String(width)} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, ORDER);
    await expect(page.getByRole("heading", { level: 1, name: /^Заказ партнёру/ })).toBeVisible();
    await expect(page.getByRole("link", { name: "ПР-2026-099" }).first()).toBeVisible();
    await settledScreenshot(page, "partner-order");
    await expectNoViolations(page, "заказ партнёру");
  });

  test(`блок отправки КП: кнопок нет — названо, кто отправляет, ${String(width)} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "manager@demo.example");
    await page.evaluate(
      `window.sessionStorage.setItem("rt.mock.quote-senders", "Демо Продавцова")`,
    );
    await spaGoto(page, QUOTE);
    const who = page.getByTestId("quote-send-who");
    await who.scrollIntoViewIfNeeded();
    await expect(who).toContainText("Демо Продавцова");
    await settledScreenshot(page, "quote-send-who");
    await expectNoViolations(page, "отправка КП");
  });
}
