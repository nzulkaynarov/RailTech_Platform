import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// TASKS-VISA-TOAST (стенд №29, F1): окно «Нужна виза» (требует действия) не лежит на кнопках списка «Задачи» вечно:
// через 10 секунд (ACTION_SECONDS) оно сворачивается в колокольчик, и кнопка нижней строки доступна. Снимки — `E2E_SCREENSHOT_DIR`.
const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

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
  test(`окно «Нужна виза» сворачивается в колокольчик, кнопка нижней строки доступна, ${String(width)}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name.includes("mobile"), "ширины задаёт сам сценарий");
    await page.setViewportSize({ width, height });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/");
    const queue = page.getByRole("region", { name: "Что ждёт вас" });
    await expect(queue).toBeVisible();
    await ready(page);
    await page.evaluate(
      `window.__rtMockPushNotification?.(${JSON.stringify({
        tab: "decisions",
        needs_action: true,
        title: "Нужна виза: Договор СТ-2026/021",
        subtitle: "Виза юриста",
      })})`,
    );
    const toast = page.locator(".ant-notification-notice", { hasText: "Нужна виза" });
    await expect(toast).toBeVisible();
    await expectNoViolations(page, `окно с действием ${String(width)}`);
    await settledScreenshot(page, `visa-toast-open-${String(width)}`);

    // не закрыто вручную — сворачивается само; в колокольчике остаётся
    await expect(toast).toHaveCount(0, { timeout: 20_000 });
    await expect(page.getByRole("button", { name: /^Центр уведомлений, \d+ нов/ })).toBeVisible();
    const buttons = queue.getByRole("button");
    const last = buttons.last();
    await last.scrollIntoViewIfNeeded();
    await last.click({ trial: true, timeout: 2_000 });
    await settledScreenshot(page, `visa-toast-collapsed-${String(width)}`);
  });
}
