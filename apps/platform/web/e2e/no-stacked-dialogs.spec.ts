import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// DIALOGS (стенд №24, находки A4 и A7): шаги решения по подписи и визе сменяют друг друга в одном окне — на экране
// не больше одного окна; «Платформа обновлена» не закрывает кнопки открытой правой панели.
// Снимки 1440 и 390 — `E2E_SCREENSHOT_DIR=docs/screens/dialogs`.
const SIGNING = "d1a00000-0000-4000-8000-000000000001";

async function at(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
}

test.beforeEach(async ({ page }) => {
  const session = await page.context().newCDPSession(page);
  await session.send("Emulation.setCPUThrottlingRate", {
    rate: Number(process.env["THROTTLE"] ?? "4"),
  });
});

test.describe("Одно окно за раз", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of [1440, 390] as const) {
    test(`решение по подписи: подтверждение заменяет окно, а не ложится поверх, ${String(width)}`, async ({
      page,
    }) => {
      await at(page, width);
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, `/dashboard/queue?signing=${SIGNING}`);
      const dialogs = page.getByRole("dialog");
      await expect(dialogs).toHaveCount(1);
      await settledScreenshot(page, `signing-1-${String(width)}`);

      await dialogs.getByRole("button", { name: "Подписать" }).click();
      await expect(page.getByRole("dialog", { name: /^Подписать .+\?$/ })).toBeVisible();
      await expect(dialogs).toHaveCount(1);
      await expectNoViolations(page, `подтверждение подписи ${String(width)}`);
      await settledScreenshot(page, `signing-2-${String(width)}`);

      // «Отмена» возвращает к первому окну — тоже одно
      await dialogs.getByRole("button", { name: "Отмена" }).click();
      await expect(dialogs).toHaveCount(1);
      await expect(dialogs.getByRole("button", { name: "Отказать" })).toBeVisible();
      await dialogs.getByRole("button", { name: "Отказать" }).click();
      await expect(dialogs).toHaveCount(1);
      await expect(page.getByRole("dialog", { name: "Причина отказа" })).toBeVisible();
    });
  }
});

test.describe("«Платформа обновлена» и правая панель", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("окно встаёт левее открытой панели и не закрывает «Перейти к решению», 1440", async ({
    page,
  }) => {
    await at(page, 1440);
    await page.goto("/login");
    await page.evaluate('window.localStorage.setItem("rt-pf-mock-whats-new", "pending")');
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/eds/documents?scope=mine");
    await page.getByRole("link", { name: "Открыть документ: Командировка в Самарканд" }).click();
    const decision = page.getByRole("link", { name: "Перейти к решению" }).first();
    await expect(decision).toBeVisible();
    const notice = page.getByRole("region", { name: "Платформа обновлена" });
    await expect(notice).toBeVisible();
    const panel = page.locator("aside").last();
    const [n, p] = [await notice.boundingBox(), await panel.boundingBox()];
    expect(n && p && n.x + n.width <= p.x).toBe(true);
    const d = await decision.boundingBox();
    expect(n && d && (n.x + n.width <= d.x || d.x + d.width <= n.x || n.y + n.height <= d.y)).toBe(
      true,
    );
    await expectNoViolations(page, "панель и окно обновления");
    await settledScreenshot(page, "update-notice-panel-1440");
  });
});
