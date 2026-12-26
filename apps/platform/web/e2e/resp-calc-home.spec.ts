import { expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait, settledScreenshot } from "./support/app";

// RESP-CALC-HOME на MSW: на «Главной» расчёт приходит тому, кто его ведёт по правилу «Мои» — исполнителю зоны или
// держателю права свободной нужной зоны, директору с правом зоны тоже; у строки причина «зона свободна — …» или
// «расчёт поручен вам». Обе ширины, axe WCAG 2.1 AA, снимки — в `E2E_SCREENSHOT_DIR`.
const WIDTHS = [1440, 390] as const;

test.describe("Главная: расчёт по правилу «Мои»", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const [who, email, reason] of [
    ["директор", "director@demo.example", "зона свободна — взять расчёт можно в самом расчёте"],
    ["инженер", "engineer@demo.example", "зона свободна — право у вас"],
  ] as const) {
    test(`${who}: строка расчёта свободной зоны с причиной`, async ({ page }) => {
      await loginAndWait(page, email);
      const queue = page.getByRole("region", { name: "Что ждёт вас" });
      const row = queue.getByRole("listitem").filter({ hasText: "ЗВ-2026-193" });
      await expect(row).toBeVisible();
      await expect(row).toContainText("Начать расчёт");
      await expect(row.getByText(reason)).toBeVisible();
      // номера письма у расчёта без резолюции нет — «по письму» не выводится (как BFF)
      await expect(row).toContainText("ООО «Демо-Сервис» · Монтаж вентиляционной линии");
      await expect(row).not.toContainText("по письму");

      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
        await row.scrollIntoViewIfNeeded();
        await expectNoViolations(page, `главная: ${who} ${String(width)}`);
        await settledScreenshot(
          page,
          `resp-calc-home-${email.split("@")[0] ?? who}-${String(width)}`,
        );
      }
    });
  }
});
