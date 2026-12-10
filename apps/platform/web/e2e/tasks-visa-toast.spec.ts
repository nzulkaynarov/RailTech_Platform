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
    // окно открыто: кнопки строк под ним нажимаются (указатель не перехватывается), мышь над ними не держит окно
    const rowButtons = page.locator("main").locator("button, a[href]");
    const covered: { x: number; y: number }[] = [];
    const count = await rowButtons.count();
    for (let i = 0; i < count; i += 1) {
      const button = rowButtons.nth(i);
      const box = await button.boundingBox();
      const tb = await toast.boundingBox();
      if (!box || !tb) continue;
      const hit =
        box.x < tb.x + tb.width &&
        box.x + box.width > tb.x &&
        box.y < tb.y + tb.height &&
        box.y + box.height > tb.y;
      if (!hit) continue;
      // что лежит поверх центра кнопки: страница (нажимается), кнопка самого окна («Прочитано», закрыть) или его тело (недопустимо)
      const top = await page.evaluate<string>(
        `(() => {
          const hit = document.elementFromPoint(${String(box.x + box.width / 2)}, ${String(box.y + box.height / 2)});
          const notice = hit?.closest(".ant-notification-notice");
          if (!notice) return "page";
          return hit?.closest("button") ? "toast-button" : "toast-body";
        })()`,
      );
      expect(top, "тело окна не должно перехватывать указатель").not.toBe("toast-body");
      if (top !== "page") continue;
      await button.click({ trial: true, timeout: 2_000 });
      covered.push({ x: box.x + box.width / 2, y: box.y + box.height / 2 });
    }
    expect(covered.length).toBeGreaterThan(0);
    await page.mouse.move(covered[0]?.x ?? 0, covered[0]?.y ?? 0);
    await settledScreenshot(page, `visa-toast-open-${String(width)}`);

    // мышь над кнопкой строки (под окном): отсчёт идёт, окно сворачивается само; в колокольчике остаётся
    await expect(toast).toHaveCount(0, { timeout: 20_000 });
    await expect(page.getByRole("button", { name: /^Центр уведомлений, \d+ нов/ })).toBeVisible();
    const last = rowButtons.last();
    await last.scrollIntoViewIfNeeded();
    await last.click({ trial: true, timeout: 2_000 });
    await settledScreenshot(page, `visa-toast-collapsed-${String(width)}`);
  });
}
