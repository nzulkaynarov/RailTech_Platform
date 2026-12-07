import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// LIST 8: «Выставить счёт» без реквизитов компании называет, чего не хватает, и ведёт в «Реквизиты и бланк».
// Снимки 1440 и 390 и axe — docs/screens/list8-requisites.
for (const width of [1440, 390] as const) {
  test(`счёт без реквизитов компании: список недостающего (${String(width)})`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "all@demo.example");
    await page.evaluate(`window.localStorage.setItem("rt-pf-mock-no-bank", "all")`);
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
    await page.getByRole("button", { name: "Выставить счёт…" }).click();
    const form = page.getByRole("form", { name: "Выставить счёт" });
    await form.getByLabel("Сумма без НДС").fill("1000");
    await form.getByLabel("Назначение").fill("Предоплата");
    await form.getByRole("button", { name: "Выставить счёт" }).click();

    const alert = form.getByRole("alert");
    await expect(alert).toContainText("Счёт не выставлен: у компании не заполнено");
    await expect(alert.getByRole("listitem")).toHaveText([
      "ИНН",
      "Юридический адрес",
      "Расчётный счёт и МФО",
    ]);
    await expect(alert.getByRole("link", { name: "Открыть «Реквизиты и бланк»" })).toBeVisible();
    const overflow = await page.evaluate(
      "document.documentElement.scrollWidth - document.documentElement.clientWidth",
    );
    expect(overflow).toBeLessThanOrEqual(0);
    // заголовок не сжимается в столбик: высота блока остаётся разумной, список виден целиком в кадре
    const box = await alert.boundingBox();
    expect(box?.height ?? 0).toBeLessThan(width === 390 ? 320 : 200);
    await alert.evaluate(`(el) => el.scrollIntoView({ block: "center" })`);
    await settledScreenshot(page, "missing-requisites");
    await expectNoViolations(page, `счёт без реквизитов, ${String(width)}`);
  });
}
