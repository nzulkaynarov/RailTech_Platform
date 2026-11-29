import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// КОЛОКОЛ-2: «письмо не доставлено» уходит из «Требуют действия», когда причина снята (ERP снимает строку, в моках —
// `__rtMockCloseNotifications`); страница поручения письма без резолюции не говорит «поручение исполнено».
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

test.describe("КОЛОКОЛ-2", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const { width, height } of SIZES) {
    test(`письмо без резолюции: статус и текст не противоречат, ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "director@demo.example");
      await spaGoto(page, "/eds/tasks/ВХ-108%2F26");
      await expect(page.getByText("Письмо ждёт резолюции")).toBeVisible();
      await expect(page.getByText("Ждёт резолюции").first()).toBeVisible();
      await expect(page.getByText("Действий от вас по этому письму не ждут")).toHaveCount(0);
      await shot(page, "task-awaiting-resolution", width);
      await expectNoViolations(page, `поручение без резолюции ${String(width)}`);
    });

    test(`«Письмо с заказом не доставлено» уходит после передачи заказа, ${String(width)}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "director@demo.example");
      await expect
        .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
        .toBeGreaterThan(0);
      await page.evaluate(
        `window.__rtMockPushNotification?.(${JSON.stringify({
          tab: "decisions",
          needs_action: true,
          title: "Письмо с заказом ЗП-2026/009 не доставлено",
          subtitle: "почта не настроена",
          object: { kind: "integration", number: "ЗП-2026/009", path: "/erp/stock/ЗП-2026%2F009" },
        })})`,
      );
      const open = page.getByRole("button", { name: /^Центр уведомлений, 4 новых?/ });
      await open.click();
      const center = page.getByRole("dialog", { name: "Центр уведомлений" });
      await expect(center.getByRole("link", { name: /не доставлено/ })).toBeVisible();
      await shot(page, "bell-order-mail-before", width);
      await page.keyboard.press("Escape");
      await page.evaluate(`window.__rtMockCloseNotifications?.("ЗП-2026/009")`);
      await page.getByRole("button", { name: /^Центр уведомлений, 3 новых/ }).click();
      const after = page.getByRole("dialog", { name: "Центр уведомлений" });
      await after.getByText("Требуют действия (2)", { exact: true }).click();
      await expect(after.getByRole("link", { name: /не доставлено/ })).toHaveCount(0);
      await shot(page, "bell-order-mail-after", width);
    });
  }
});
