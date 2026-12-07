import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// NUM-LINKS (стенд 24, A3): у принятой клиентом сделки номер уже проектный, а экран «Расчёт по заявке» подписан номером
// заявки. R3: «Добавить e-mail» на КП открывает карточку контрагента, а не список. Снимки — в E2E_SCREENSHOT_DIR.
const WIDTHS = [1440, 390] as const;
const ACCEPTED = "ЗВ-2026-079";

async function shot(page: Page, name: string): Promise<void> {
  await page.mouse.move(0, 0);
  await settledScreenshot(page, name);
}

for (const width of WIDTHS) {
  test(`расчёт принятой заявки подписан номером заявки (${String(width)})`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширину задаёт сам спек");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "universal@demo.example");
    await spaGoto(page, `/erp/calc/${encodeURIComponent(ACCEPTED)}`);
    await expect(
      page.getByRole("heading", { level: 1, name: "Расчёт по заявке RQ-2026-079" }),
    ).toBeVisible();
    await expectNoViolations(page, `numlinks-calc-${String(width)}`);
    await shot(page, `numlinks-calc-${String(width)}`);
  });
}
