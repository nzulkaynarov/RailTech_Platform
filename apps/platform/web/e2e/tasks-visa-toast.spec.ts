import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// TASKS-VISA-TOAST (стенд №29, F1): окно «Нужна виза» (требует действия) не лежит на кнопках списка «Задачи» вечно:
// пока оно открыто, основное окно сжато над ним и кнопки строк не закрыты; через 10 секунд (ACTION_SECONDS) оно сворачивается в колокольчик, и кнопка нижней строки доступна. Снимки — `E2E_SCREENSHOT_DIR`.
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
    const main = page.locator("main");
    const heightBefore = (await main.boundingBox())?.height ?? 0;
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
    if (width > 600) {
      // окно открыто: основное окно сжато над ним, ни одна видимая кнопка строки не лежит под окном (видимость, а не только доступность указателю)
      await expect
        .poll(async () => {
          const mb = await main.boundingBox();
          const tb = await toast.boundingBox();
          return mb && tb ? mb.y + mb.height <= tb.y + 1 : false;
        })
        .toBe(true);
      const rowButtons = main.locator("button, a[href]");
      const count = await rowButtons.count();
      const tb = await toast.boundingBox();
      const mb = await main.boundingBox();
      let visible = 0;
      for (let i = 0; i < count; i += 1) {
        const box = await rowButtons.nth(i).boundingBox();
        if (!box || !tb || !mb) continue;
        if (box.y >= mb.y + mb.height || box.y + box.height <= mb.y) continue;
        visible += 1;
        const overlap =
          box.x < tb.x + tb.width &&
          box.x + box.width > tb.x &&
          box.y < tb.y + tb.height &&
          box.y + box.height > tb.y;
        expect(overlap, "окно не должно лежать на кнопке строки").toBe(false);
      }
      expect(visible).toBeGreaterThan(0);
    } else {
      // телефон (UI-SMALLS-2): рабочее окно не сжимается, а в конце прокрутки есть место — нижняя кнопка выходит из-под окна
      expect((await main.boundingBox())?.height).toBe(heightBefore);
      const lowest = main.locator("button, a[href]").last();
      await lowest.evaluate((el) => {
        el.scrollIntoView({ block: "center" });
      });
      await lowest.click({ trial: true, timeout: 2_000 });
      await expect(toast).toBeVisible();
    }
    // нажатие в тело окна не уходит в строку под ним
    let posted = false;
    page.on("request", (r) => {
      if (r.method() === "POST") posted = true;
    });
    const at = await toast.boundingBox();
    if (at) await page.mouse.click(at.x + 40, at.y + at.height / 2);
    expect(posted).toBe(false);
    await page.mouse.move(5, 5);
    await settledScreenshot(page, `visa-toast-open-${String(width)}`);

    // окно сворачивается само; в колокольчике остаётся
    await expect(toast).toHaveCount(0, { timeout: 20_000 });
    await expect(page.getByRole("button", { name: /^Центр уведомлений, \d+ нов/ })).toBeVisible();
    const last = page.locator("main").locator("button, a[href]").last();
    await last.scrollIntoViewIfNeeded();
    await last.click({ trial: true, timeout: 2_000 });
    await settledScreenshot(page, `visa-toast-collapsed-${String(width)}`);
  });
}
