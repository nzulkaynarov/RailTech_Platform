import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ЗАКАЗ-3: у режима «На дефицит заявки» сказано, откуда цены. Снимки 1440 и 390 и axe — docs/screens/manualprice.
test("ЗАКАЗ-3: «На дефицит заявки» говорит, что цены — партнёра или из расчёта", async ({
  page,
}) => {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  await loginAndWait(page, "supply@demo.example");
  await spaGoto(page, "/erp/stock/new?mode=shortage");
  await expect(page.getByRole("radio", { name: "На дефицит заявки" })).toBeChecked();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(
      page.getByText("Цены — партнёра, а если их нет — из расчёта.", { exact: false }),
    ).toBeVisible();
    if (dir)
      await page.screenshot({ path: `${dir}/order-shortage-${String(width)}.png`, fullPage: true });
    await expectNoViolations(page, `Новый заказ, на дефицит, ${String(width)} px`);
  }
});
