import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { leadAction } from "./support/leadActions";

// QUIET-FAIL-1: браузер не дал записать в буфер, а текста на экране нет — окно показывает его в фокусе и выделенным,
// Ctrl+C сразу копирует. Настоящий браузер: фокус в окне jsdom не доказывает. Снимки — `E2E_SCREENSHOT_DIR`.
const SIZES = [
  { width: 1512, height: 900 },
  { width: 1280, height: 800 },
  { width: 390, height: 844 },
] as const;

for (const { width, height } of SIZES) {
  test(`отказ буфера: ссылка на бота выделена в окне, ${String(width)}`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширины задаёт сам сценарий");
    await page.addInitScript(() => {
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText: () => Promise.reject(new Error("denied")) },
      });
    });
    await page.setViewportSize({ width, height });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/leads?lead=L-2077&panel=open&tab=lead");
    const panel =
      width > 600
        ? page.locator("#pf-context-panel")
        : page.getByRole("dialog", { name: "Карточка лида" });
    await leadAction(page, panel, "Скопировать ссылку на бота");

    const field = page.getByRole("textbox", { name: "Текст для копирования" });
    await expect(field).toBeFocused();
    const picked = await field.evaluate((node: HTMLTextAreaElement) => ({
      selected: node.value.slice(node.selectionStart, node.selectionEnd),
      value: node.value,
      overflow: node.scrollWidth - node.clientWidth,
    }));
    expect(picked.value).not.toBe("");
    expect(picked.selected).toBe(picked.value);
    expect(picked.overflow).toBeLessThanOrEqual(0);
    await settledScreenshot(page, "copy-refused");
    await expectNoViolations(page, "окно отказа копирования");
  });
}
