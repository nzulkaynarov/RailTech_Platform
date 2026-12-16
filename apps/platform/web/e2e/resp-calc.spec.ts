import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// RESP-CALC (на MSW): зона расчёта называет, кто делает строки и визу; шаг «Резолюция» при «не нужна» — «не требуется».
// axe 0 и снимки 1512, 1440 и 390 (`E2E_SCREENSHOT_DIR=docs/screens/resp-calc`).
const WIDTHS = [1512, 1440, 390] as const;
const NUMBER = "ЗВ-2026-097";

async function shot(page: Page, name: string, width: number): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.mouse.move(0, 0);
  await waitForMotionEnd(page);
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

for (const width of WIDTHS) {
  test(`менеджер без права зоны видит, кто ведёт расчёт, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();
    await expect(page.getByText(/^Строки и визу по товарам делает: /)).toBeVisible();
    await expect(page.getByText(/^Строки и визу по услугам делает: /)).toBeVisible();
    await expect(page.getByText("Только просмотр.")).toHaveCount(0);
    await shot(page, "calc-who", width);
    await expectNoViolations(page, "расчёт: кто ведёт зону");
  });
}

for (const width of WIDTHS) {
  test(`«Резолюция не нужна»: шаг помечен «не требуется», ${String(width)} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-no-resolution", "1");`);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent(NUMBER)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${NUMBER}` }),
    ).toBeVisible();
    const steps = page.getByRole("list", { name: `Путь заявки ${NUMBER}` });
    await expect(steps.locator(".pf-step--skipped")).toContainText("Резолюция");
    await expect(steps.locator(".pf-step--skipped")).toContainText("не требуется");
    await shot(page, "calc-stepper", width);
    await expectNoViolations(page, "расчёт: путь без резолюции");
  });
}
