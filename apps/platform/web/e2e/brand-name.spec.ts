import { expect, test } from "@playwright/test";

import { loginAndWait, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// MAIL-SIG-1: название продукта — бренд «Ромашка» (юридическое «ООО «Ромашка»» остаётся в реквизитах бланка письма):
// заголовок вкладки, экран входа и буквы логотипа. Снимки — E2E_SCREENSHOT_DIR (docs/screens/mailsig1).
const dir = process.env["E2E_SCREENSHOT_DIR"];

for (const width of [1440, 390] as const) {
  test(`бренд на входе и во вкладке, ${String(width)}`, { tag: "@mobile" }, async ({ page }) => {
    test.skip(test.info().project.name !== "chromium", "ширины задаёт сам сценарий");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.addInitScript("window.localStorage.setItem('rt-pf-mock-brand', 'Ромашка')");
    await page.goto("/login");
    // марка — буквы бренда («РО»), а не юридического названия («ОО»)
    await expect(
      page.locator("span[aria-hidden='true']").getByText("РО", { exact: true }),
    ).toBeVisible();
    await expect(page.getByText("ОО", { exact: true })).toHaveCount(0);
    await waitForMotionEnd(page);
    if (dir) await page.screenshot({ path: `${dir}/login-brand-${String(width)}.png` });
    await expectNoViolations(page, "вход с брендом");

    if (width === 1440) {
      await loginAndWait(page, "admin@demo.example");
      await expect(page).toHaveTitle(/Ромашка/);
      await expect(page).not.toHaveTitle(/ООО/);
      await waitForMotionEnd(page);
      if (dir) await page.screenshot({ path: `${dir}/tab-brand-1440.png` });
    }
  });
}
