import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";

// Search field with a button: the frame and the button share one height, the text sits in the middle. On a phone the text
// is 16 px and the button of a touch screen is 44 px: a height set on the inner input pushed the text to the bottom border
// and left a step between the field and the button.
interface Geometry {
  heightGap: number;
  offCentre: number;
  spare: number;
}

// The e2e project is typed without DOM: the measuring code goes to the page as a string.
const MEASURE = `(() => {
  const el = document.querySelector(".ant-input-search");
  const input = el.querySelector("input");
  const frame = (input.closest(".ant-input-affix-wrapper") ?? input).getBoundingClientRect();
  const button = el.querySelector(".ant-input-search-button").getBoundingClientRect();
  const inner = input.getBoundingClientRect();
  const css = getComputedStyle(input);
  const line = css.lineHeight === "normal" ? parseFloat(css.fontSize) * 1.2 : parseFloat(css.lineHeight);
  return {
    heightGap: Math.abs(frame.height - button.height),
    offCentre: Math.abs(frame.top + frame.height / 2 - (inner.top + inner.height / 2)),
    // Exact height minus borders: clientHeight is rounded to a whole pixel, a 25.14 px line would "not fit" into 25
    spare:
      Math.round(
        (inner.height -
          ["borderTopWidth", "borderBottomWidth", "paddingTop", "paddingBottom"].reduce((sum, key) => sum + parseFloat(css[key]), 0) -
          line) * 100,
      ) / 100,
  };
})()`;

const SCREENS = [
  ["/crm/clients", "clients"],
  ["/erp/stock?view=orders", "orders"],
  ["/erp/stock?view=shipments", "shipments"],
  ["/erp/requests", "requests"],
  ["/eds/mail", "mail"],
] as const;

for (const [mode, use] of [
  ["touch-390", { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }],
  ["390", { viewport: { width: 390, height: 844 } }],
  ["1440", { viewport: { width: 1440, height: 900 } }],
] as const) {
  test.describe(`поиск с кнопкой, ${mode}`, () => {
    test.use(use);

    test("рамка и кнопка одной высоты, текст по центру", async ({ page }) => {
      await loginAndWait(page, "director@demo.example");
      for (const [path, name] of SCREENS) {
        await spaGoto(page, path);
        await expect(page.locator(".ant-input-search").first(), name).toBeVisible();
        await settledScreenshot(page, `search-${name}-${mode}`);
        const box = await page.evaluate<Geometry>(MEASURE);
        expect(box.heightGap, `${name}: field and button height`).toBeLessThanOrEqual(1);
        expect(box.offCentre, `${name}: text off centre`).toBeLessThanOrEqual(1);
        expect(box.spare, `${name}: text line fits`).toBeGreaterThanOrEqual(0);
      }
    });
  });
}
