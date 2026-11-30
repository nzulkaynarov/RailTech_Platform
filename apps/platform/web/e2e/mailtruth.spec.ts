import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ПОЧТА-ПРАВДА на MSW, 1512×982 и 390×844, axe WCAG 2.1 AA: письмо-приглашение партнёру не ушло (почта не настроена) —
// ни тег в шапке карточки, ни тег блока «Доступ в кабинет» не говорят «приглашён»; в колокольчике — строка с советом по
// причине. Снимки — в E2E_SCREENSHOT_DIR (docs/screens/mailtruth), если он задан.
const SIZES = [
  { width: 1512, height: 982 },
  { width: 390, height: 844 },
] as const;

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

test.describe("ПОЧТА-ПРАВДА", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const { width, height } of SIZES) {
    test(`карточка партнёра: письмо не ушло, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/crm/clients?partner=3&panel=open&tab=card");
      const roles = page.getByRole("list", { name: "Роли" });
      await expect(roles.getByText("Партнёр, поставщик — приглашение не отправлено")).toBeVisible();
      const block = page
        .locator("section")
        .filter({ has: page.getByRole("heading", { name: "Доступ в кабинет" }) });
      await expect(block.getByText("Приглашение не отправлено", { exact: true })).toBeVisible();
      await expect(block.getByText("Приглашён", { exact: true })).toHaveCount(0);
      await roles.scrollIntoViewIfNeeded();
      await shot(page, "partner-card-header-unsent");
      await block.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `карточка партнёра ${String(width)}`);
      await shot(page, "partner-card-unsent");
    });

    test(`колокольчик: совет по причине, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await loginAndWait(page, "supply@demo.example");
      await expect
        .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
        .toBeGreaterThan(0);
      await page.evaluate(
        `window.__rtMockPushNotification?.(${JSON.stringify({
          tab: "decisions",
          title: "Приглашение в кабинет не доставлено: ООО «Поставщик Восток»",
          subtitle: "buyer@vostok-supply.example: почта не настроена. Сообщите администратору.",
          read: false,
          needs_action: true,
        })})`,
      );
      await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
      const center = page.getByRole("dialog", { name: "Центр уведомлений" });
      await expect(center.getByText(/Приглашение в кабинет не доставлено/).first()).toBeVisible();
      await expect(center.getByText(/Сообщите администратору/).first()).toBeVisible();
      await expectNoViolations(page, `колокольчик ${String(width)}`);
      await shot(page, "bell-mail-not-configured");
    });
  }
});
