import { type Page, expect, test } from "@playwright/test";

import { loginAndWait } from "./support/app";
import { expectNoViolations } from "./support/axe";

// КОЛОКОЛ-3: сделанное уходит из «Требуют действия» у всех ролей (§17.5). Закрытие делает ERP при чтении списка
// (`notifications/done.py`, тесты ERP); здесь — что видит сотрудник: строка с заданием есть, причина снята — строки нет.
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

const CASES = [
  {
    who: "manager@demo.example",
    shot: "bell-draft-invoice",
    number: "СЧ-2026/041",
    title: "Счёт создан черновиком: проверьте и выставьте",
    path: "/erp/finance/invoices",
  },
  {
    who: "engineer@demo.example",
    shot: "bell-calc-task",
    number: "PRJ-2026-007",
    title: "Задание на расчёт PRJ-2026-007",
    path: "/eds/projects",
  },
  {
    who: "supply@demo.example",
    shot: "bell-partner-shipped",
    number: "ЗП-2026/012",
    title: "Партнёр отгрузил заказ ЗП-2026/012",
    path: "/erp/stock/ЗП-2026%2F012",
  },
] as const;

test.describe("КОЛОКОЛ-3", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const { width, height } of SIZES) {
    for (const c of CASES) {
      test(`«${c.title}» уходит, когда сделано (${c.who}), ${String(width)}`, async ({ page }) => {
        await page.setViewportSize({ width, height });
        await loginAndWait(page, c.who);
        await expect
          .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
          .toBeGreaterThan(0);
        await page.evaluate(
          `window.__rtMockPushNotification?.(${JSON.stringify({
            tab: "decisions",
            needs_action: true,
            title: c.title,
            subtitle: c.number,
            object: { kind: "integration", number: c.number, path: c.path },
          })})`,
        );
        await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
        const center = page.getByRole("dialog", { name: "Центр уведомлений" });
        await expect(center.getByRole("link", { name: c.title })).toBeVisible();
        await shot(page, `${c.shot}-before`, width);
        await page.keyboard.press("Escape");
        await page.evaluate(`window.__rtMockCloseNotifications?.(${JSON.stringify(c.number)})`);
        await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
        const after = page.getByRole("dialog", { name: "Центр уведомлений" });
        await after
          .getByText(/^Требуют действия/)
          .last()
          .click();
        await expect(after.getByRole("link", { name: c.title })).toHaveCount(0);
        await shot(page, `${c.shot}-after`, width);
        await expectNoViolations(page, `колокольчик после «${c.title}» ${String(width)}`);
      });
    }
  }
});
