import { expect, test } from "@playwright/test";

import { login, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// FX-RETRY-1 на MSW: «Задачи» того, кто может ввести курс, когда автозагрузка курса ЦБ не проходит. Снимки
// 1512, 1280, 390 и 1920 и axe 0 (`E2E_SCREENSHOT_DIR=docs/screens/fx-retry-1`).
const WIDTHS = [1512, 1280, 390, 1920] as const;
const LINE = /Курс ЦБ не загружается\. Последний курс — /;

test.describe("Курс ЦБ не загружается", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("строка на «Задачах» ведёт к вводу курса", async ({ page }) => {
    await login(page, "director@demo.example");
    await page.evaluate(() => {
      window.localStorage.setItem(
        "rt-pf-mock-fx-notice",
        JSON.stringify({
          last_rate_date: "2026-10-24",
          stops_on: "2026-11-01",
          stopped: false,
          currencies: [],
        }),
      );
    });
    await page.goto("/dashboard/queue");
    const line = page.getByRole("note").filter({ hasText: LINE });
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await expect(line).toBeVisible();
      await expectNoViolations(page, `queue-fx-rate ${String(width)}`);
      const overflow = await page.evaluate<number>(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth",
      );
      expect(overflow).toBeLessThanOrEqual(0);
      await settledScreenshot(page, `queue-fx-rate`);
    }

    // затронуты не все валюты: строка называет их
    await page.evaluate(() => {
      window.localStorage.setItem(
        "rt-pf-mock-fx-notice",
        JSON.stringify({
          last_rate_date: "2026-10-24",
          stops_on: "2026-11-01",
          stopped: false,
          currencies: ["EUR", "CNY", "RUB"],
        }),
      );
    });
    await page.reload();
    const some = page.getByRole("note").filter({ hasText: "Не обновлён курс EUR, CNY, RUB" });
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await expect(some).toBeVisible();
      await expectNoViolations(page, `queue-fx-rate-some ${String(width)}`);
      await settledScreenshot(page, `queue-fx-rate-some`);
    }

    await page.setViewportSize({ width: 1512, height: 900 });
    await some.getByRole("link", { name: "Ввести курс" }).click();
    await expect(page).toHaveURL(/\/admin\/taxes/);
  });
});
