import { expect, test } from "@playwright/test";

import { login, settledScreenshot } from "./support/app";
import { expectNoViolations } from "./support/axe";

// LEAD-SIGNAL-1 на MSW: «Главная» администратора, когда ни в «Первом контакте», ни в «Продажах» нет того, кто может
// принять запрос с сайта. Снимки 1512, 1280, 390 и axe 0 (`E2E_SCREENSHOT_DIR=docs/screens/lead-signal-1`).
const WIDTHS = [1512, 1280, 390] as const;
const LINE =
  "За первый контакт никто не отвечает: сигнал о запросе с сайта получает владелец платформы.";

test.describe("Сигнал о запросе с сайта: нет ответственного", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  test("«Главная» называет причину и ведёт в зоны ответственности", async ({ page }) => {
    await login(page, "admin@demo.example");
    await page.evaluate('window.localStorage.setItem("rt-pf-mock-no-first-contact", "1")');
    await page.goto("/dashboard/queue");
    const line = page.getByRole("note").filter({ hasText: LINE });
    const assign = line.getByRole("link", { name: "Назначить ответственного за первый контакт" });
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await expect(assign).toBeVisible();
      await expectNoViolations(page, `home-no-first-contact ${String(width)}`);
      const overflow = await page.evaluate<number>(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth",
      );
      expect(overflow).toBeLessThanOrEqual(0);
      await settledScreenshot(page, "home-no-first-contact");
    }

    await assign.click();
    await expect(page).toHaveURL(/\/admin\/zones/);
    await expect(page.getByText("Первый контакт").first()).toBeVisible();
  });
});
