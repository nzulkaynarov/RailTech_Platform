import { expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait, settledScreenshot as shot, spaGoto } from "./support/app";

// WAY-OUT: отказ и недоступное действие называют тех, кто может. MSW, 1440 и 390, axe; снимки — в E2E_SCREENSHOT_DIR.
const WIDTHS = [1440, 390] as const;
const WHO = /Это могут: .+\./;

test.describe("Недоступное действие называет, кто может", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    const size = { width, height: width === 390 ? 844 : 900 };

    test(`заявка ждёт резолюции: названо, кто её накладывает, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "universal@demo.example");
      await spaGoto(page, `/erp/calc/${encodeURIComponent("ЗВ-2026-120")}`);
      await expect(page.getByText("Дарья Директорова · Директор")).toBeVisible();
      await expectNoViolations(page, `заявка ${String(width)}`);
      await shot(page, "request-waiting");
    });

    test(`КП ждёт решения: «Только просмотр» называет, кто решает, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/115")}`);
      await expect(page.getByTestId("who-can").first()).toContainText(WHO);
      await expectNoViolations(page, `КП ${String(width)}`);
      await shot(page, "quote-readonly");
    });

    test(`счёт: панель «Только просмотр» называет, кто подтверждает оплату, ${String(width)} px`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/eds/payments");
      await page.getByRole("link", { name: "Показать счёт СЧ-2026/142 в боковом окне" }).click();
      await expect(page.getByTestId("who-can").first()).toContainText(WHO);
      await expectNoViolations(page, `счёт ${String(width)}`);
      await shot(page, "invoice-readonly");
    });
  }
});
