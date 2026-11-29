import { type Page, expect, test } from "@playwright/test";

import { loginAndWait } from "./support/app";
import { expectNoViolations } from "./support/axe";

// КОЛОКОЛ-1: решённое задание уходит из «Требуют действия» (в моках — `__rtMockCloseNotifications`, в BFF — событие
// `notice_resolved`). Директор: КП и договор; юрист: виза. Снимки — при `E2E_SCREENSHOT_DIR`.
const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

async function shot(page: Page, name: string, width: number): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
}

async function ready(page: Page): Promise<void> {
  await expect
    .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
    .toBeGreaterThan(0);
  await page.waitForTimeout(300);
}

async function openBell(page: Page, name: RegExp) {
  await page.getByRole("button", { name }).click();
  const center = page.getByRole("dialog", { name: "Центр уведомлений" });
  await expect(center).toBeVisible();
  return center;
}

async function close(page: Page, number: string): Promise<void> {
  await page.evaluate(`window.__rtMockCloseNotifications?.(${JSON.stringify(number)})`);
}

test.describe("Колокольчик: выполненное уходит из «Требуют действия»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const { width, height } of SIZES) {
    test(`директор: после решения по КП счётчик уменьшается, строка остаётся прочитанной, ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "director@demo.example");
      await ready(page);

      let center = await openBell(page, /^Центр уведомлений, 3 новых/);
      await expect(center.getByText("Требуют действия (2)", { exact: true })).toBeVisible();
      await shot(page, "bell-dir-before", width);
      await page.keyboard.press("Escape");
      await expect(center).toBeHidden();

      await close(page, "КП-2026/118");
      center = await openBell(page, /^Центр уведомлений, 2 новых/);
      await expect(center.getByText("Требуют действия (1)", { exact: true })).toBeVisible();
      await center.getByText("Требуют действия (1)", { exact: true }).click();
      await expect(center.getByRole("link", { name: /ДОГ-2026\/091/ })).toBeVisible();
      await expect(center.getByRole("link", { name: /КП-2026\/118/ })).toHaveCount(0);
      await shot(page, "bell-dir-after", width);
      await expectNoViolations(page, `колокольчик директора ${String(width)}`);
    });

    test(`юрист: виза в «Требуют действия», после визы строки там нет, ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "lawyer@demo.example");
      await ready(page);
      await page.evaluate(
        `window.__rtMockPushNotification?.(${JSON.stringify({
          tab: "decisions",
          needs_action: true,
          title: "Нужна виза: Договор ДОГ-2026/091",
          subtitle: "Виза юриста",
          object: {
            kind: "contract",
            number: "ДОГ-2026/091",
            path: "/eds/projects/%D0%9F%D0%A0-2026-097",
          },
        })})`,
      );

      let center = await openBell(page, /^Центр уведомлений, 1 новых?/);
      await expect(center.getByText("Требуют действия (1)", { exact: true })).toBeVisible();
      await expect(center.getByRole("link", { name: /Нужна виза/ })).toBeVisible();
      await shot(page, "bell-law-before", width);
      await page.keyboard.press("Escape");
      await expect(center).toBeHidden();

      await close(page, "ДОГ-2026/091");
      center = await openBell(page, /^Центр уведомлений$/);
      await expect(center.getByText("Требуют действия", { exact: true })).toBeVisible();
      await expect(center.getByText("Требуют действия (1)", { exact: true })).toHaveCount(0);
      await expect(center.getByRole("link", { name: /Нужна виза/ })).toBeVisible();
      await shot(page, "bell-law-after", width);
      await expectNoViolations(page, `колокольчик юриста ${String(width)}`);
    });
  }
});
