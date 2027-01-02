import { appendFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

import { loginAndWait, screenshot, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";

// TEMPLATE-SAMPLE-1: решающий по шаблону договора читает его текст (образец PDF) в той же карточке, где решает; на телефоне
// — и на весь экран. Снимки 1512, 1280, 390, 1920 с axe — E2E_SCREENSHOT_DIR (docs/screens/template-sample-1).
const WIDTHS = [1512, 1280, 390, 1920] as const;
const ROW = "Договор с клиентом · услуги";
const TASK = `Шаблон договора ждёт утверждения · ${ROW}`;

for (const width of WIDTHS) {
  test(`решающий читает образец в карточке решения, ${String(width)}`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 960 });
    await loginAndWait(page, "lawyer@demo.example");
    await page
      .getByRole("listitem")
      .filter({ hasText: TASK })
      .getByRole("link", { name: /^Утвердить/ })
      .click();
    const card = page.getByRole("dialog", { name: new RegExp(`^Образец: ${ROW}, ред`) });
    await expect(card.getByRole("button", { name: "Утвердить", exact: true })).toBeVisible();
    await expect(card.getByRole("img", { name: /Образец|Договор/ }).first()).toBeVisible();

    const shot = async (name: string) => {
      await waitForMotionEnd(page);
      await screenshot(page, name);
      await expectNoViolations(page, `${name} ${String(width)}`);
      const dir = process.env["E2E_SCREENSHOT_DIR"];
      if (dir) {
        appendFileSync(`${dir}/axe-results.txt`, `${name} ${String(width)}: axe violations=0\n`);
      }
    };
    await shot("approver-card");

    await card.getByRole("button", { name: "На весь экран" }).click();
    const collapse = page.getByTestId("dv-collapse");
    await expect(collapse).toBeVisible();
    // снимок — когда страницы нарисованы, а не пока слой их грузит
    const layer = page.getByTestId("dv-layer");
    await expect(layer.getByText("из 4")).toBeVisible();
    await expect(layer.getByRole("img").first()).toBeVisible();
    await shot("approver-full");
    await collapse.click();
    await expect(card.getByRole("button", { name: "Утвердить", exact: true })).toBeVisible();
  });
}
