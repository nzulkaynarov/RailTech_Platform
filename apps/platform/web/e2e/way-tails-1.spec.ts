import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// WAY-TAILS-1: действия по счёту — ответ сервера. Кому кнопка не положена, тому названо, кто это делает.
// MSW; снимки 1440/390 и axe — docs/screens/way-tails-1/.
const WIDTHS = [1440, 390] as const;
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
