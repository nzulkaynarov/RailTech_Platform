import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// TOAST-CALM (стенд №27, F2): всплывающие уведомления о событиях не закрывают кнопки открытой карточки лида
// («Взять», «Запросить номер»): не больше двух, левее правой панели (на телефоне — внизу над панелью модулей), информационные
// гаснут сами, «ещё N» — в колокольчик. Снимки 1440 и 390 — `E2E_SCREENSHOT_DIR` (docs/screens/toast-calm).
const SIZES = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
] as const;

async function push(page: Page, note: Record<string, unknown>): Promise<void> {
  await page.evaluate(`window.__rtMockPushNotification?.(${JSON.stringify(note)})`);
}

async function ready(page: Page): Promise<void> {
  await expect
    .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
    .toBeGreaterThan(0);
  await expect
    .poll(() =>
      page.evaluate(
        `Object.keys(window.localStorage).some((k) => k.startsWith("rt-pf-notify-seen:"))`,
      ),
    )
    .toBe(true);
  await page.waitForTimeout(300);
}

for (const { width, height } of SIZES) {
  test.describe(`Спокойные уведомления над карточкой лида, ${String(width)}`, () => {
    test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

    test("три события: окон не больше двух, кнопки карточки доступны, окна гаснут сами", async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2044&panel=open&tab=lead");
      const card =
        width > 600
          ? page.locator("#pf-context-panel")
          : page.getByRole("dialog", { name: "Карточка лида" });
      await expect(card.getByRole("button", { name: "Запросить номер" })).toBeVisible();
      await ready(page);

      for (const title of ["Клиент открыл КП", "Пришло письмо", "Сводка недели готова"]) {
        await push(page, { tab: "clients", needs_action: false, title, subtitle: "Демо-Трейд" });
      }
      const toasts = page.locator(".ant-notification-notice");
      await expect(toasts.first()).toBeVisible();
      expect(await toasts.count()).toBeLessThanOrEqual(2);
      await page.waitForTimeout(500);

      // окна не лежат на кнопках панели: действие доступно по проверке попадания (trial click не нажимает)
      const ask = card.getByRole("button", { name: "Запросить номер" });
      await ask.click({ trial: true, timeout: 2_000 });
      const take = card.getByRole("button", { name: "Взять", exact: true });
      if ((await take.count()) > 0) await take.click({ trial: true, timeout: 2_000 });
      if (width > 600) {
        const [t, p] = [await toasts.first().boundingBox(), await card.boundingBox()];
        expect(t && p && t.x + t.width <= p.x).toBe(true);
      }
      await expectNoViolations(page, `карточка лида и окна ${String(width)}`);
      await settledScreenshot(page, `toast-lead-${String(width)}`);

      // информационные окна гаснут сами; всё осталось в колокольчике
      await expect(toasts).toHaveCount(0, { timeout: 15_000 });
      await expect(page.getByRole("button", { name: /^Центр уведомлений, \d+ нов/ })).toBeVisible();
      await ask.click();
    });

    test("окно «требует решения» остаётся, но кнопок карточки не закрывает", async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, "/crm/leads?lead=L-2044&panel=open&tab=lead");
      await ready(page);
      await push(page, { tab: "decisions", needs_action: true, title: "Нужно ваше решение" });
      const toast = page.locator(".ant-notification-notice", { hasText: "Нужно ваше решение" });
      await expect(toast).toBeVisible();
      await page.waitForTimeout(7_500);
      await expect(toast).toBeVisible();
      const card =
        width > 600
          ? page.locator("#pf-context-panel")
          : page.getByRole("dialog", { name: "Карточка лида" });
      await card.getByRole("button", { name: "Запросить номер" }).click({ trial: true });
    });
  });
}
