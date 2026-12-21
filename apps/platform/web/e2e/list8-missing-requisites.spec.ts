import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, confirmSend } from "./support/app";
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
    await confirmSend(page);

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
    // заголовок не сжимается в столбик: высота блока остаётся разумной
    const box = await alert.boundingBox();
    expect(box?.height ?? 0).toBeLessThan(width === 390 ? 320 : 200);
    // страница прокручивается в контейнере .pf-main: ставим блок у верха кадра, выше нижней навигации
    const viewport = page.viewportSize();
    const barLocator = page.locator(".pf-bottom-bar");
    const bar = (await barLocator.isVisible()) ? await barLocator.boundingBox() : null;
    const limit = bar && bar.height > 0 && bar.y > 0 ? bar.y : (viewport?.height ?? 0);
    // прокрутка плавная и раскладка ещё доезжает: подтягиваем блок к верху кадра, пока он целиком не встанет выше навигации
    await expect
      .poll(async () => {
        const r = await alert.boundingBox();
        if (r !== null && r.y >= 0 && r.y + r.height <= limit) return true;
        await page.evaluate(
          `(() => { const el = document.querySelector('[role="form"][aria-label="Выставить счёт"] [role="alert"]') ?? document.querySelector('form [role="alert"]'); const main = document.querySelector(".pf-main"); if (el && main) main.scrollTo({ top: main.scrollTop + el.getBoundingClientRect().top - 80, behavior: "instant" }); })()`,
        );
        return false;
      })
      .toBe(true);
    await settledScreenshot(page, "missing-requisites");
    await expectNoViolations(page, `счёт без реквизитов, ${String(width)}`);
  });
}
