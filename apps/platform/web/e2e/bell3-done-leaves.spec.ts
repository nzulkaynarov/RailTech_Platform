import { readFileSync } from "node:fs";
import path from "node:path";

import { type Page, expect, test } from "@playwright/test";

import { loginAndWait } from "./support/app";
import { expectNoViolations } from "./support/axe";

// КОЛОКОЛ-3: сделанное уходит из «Требуют действия» у всех ролей (§17.5). Закрытие делает ERP при чтении списка
// (`notifications/done.py`, тесты ERP); здесь — что видит сотрудник. Строки — не придуманные: это ответ BFF (`map_erp`,
// `map_crm`) на строки, какими их отдаёт ERP, вкладка и «ждёт действия» — как в продукте (`bff/tests/test_bell3_rows.py`
// сверяет фикстуру с кодом BFF). Директор: о подписи, которую поставил сам автор, ERP строки не создаёт — «после» без неё.
interface Row {
  who: string;
  shot: string;
  number: string;
  item: { title: string };
}
const rows = JSON.parse(
  readFileSync(path.join(import.meta.dirname, "fixtures", "bell3-bff-rows.json"), "utf8"),
) as Row[];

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

test.describe("КОЛОКОЛ-3", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const { width, height } of SIZES) {
    for (const c of rows) {
      const own = c.number === "";
      test(`«${c.item.title}» ${own ? "о своей подписи не приходит" : "уходит, когда сделано"} (${c.who}), ${String(width)}`, async ({
        page,
      }) => {
        await page.setViewportSize({ width, height });
        await loginAndWait(page, c.who);
        await expect
          .poll(() => page.evaluate("window.__rtMockStreamCount?.() ?? 0"), { timeout: 5_000 })
          .toBeGreaterThan(0);
        await page.evaluate(`window.__rtMockPushNotification?.(${JSON.stringify(c.item)})`);
        await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
        const center = page.getByRole("dialog", { name: "Центр уведомлений" });
        await expect(center.getByText(c.item.title).first()).toBeVisible();
        await shot(page, `${c.shot}-before`, width);
        await page.keyboard.press("Escape");
        if (own) {
          await page.reload();
          await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        } else {
          await page.evaluate(`window.__rtMockCloseNotifications?.(${JSON.stringify(c.number)})`);
        }
        await page.getByRole("button", { name: /^Центр уведомлений/ }).click();
        const after = page.getByRole("dialog", { name: "Центр уведомлений" });
        await after
          .getByText(/^Требуют действия/)
          .last()
          .click();
        await expect(after.getByText(c.item.title)).toHaveCount(0);
        await shot(page, `${c.shot}-after`, width);
        await expectNoViolations(page, `колокольчик после «${c.item.title}» ${String(width)}`);
      });
    }
  }
});
