import { expect, test } from "@playwright/test";

import { login } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { accessOf } from "./support/rbac";

// BELL-OWN-SIGNALS на MSW: сотрудник с лидами без «Моей очереди» видит свои уведомления; «Профиль → Уведомления» без
// Telegram говорит правду. Снимки — при `E2E_SCREENSHOT_DIR`.
const WIDTHS = [1440, 390] as const;

test.describe("Свои сигналы без «Моей очереди» и без Telegram", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`колокольчик и профиль, ${String(width)}`, async ({ page }) => {
      // Роль «Лиды + Органайзер»: лиды есть, «Моей очереди» нет (хранилище ролей мока: id шаблона — 7).
      const access: Record<string, string> = { ...accessOf("REGISTRAR"), "crm.leads": "full" };
      delete access["dashboard.queue"];
      const roles = [
        {
          id: "7",
          name: "Лиды + Органайзер",
          description: "",
          system: false,
          code: "tpl:REGISTRAR",
          version: 1,
          access,
          restricted_fields: [],
          updated_at: "2026-10-23T06:00:00.000Z",
        },
      ];
      await page.addInitScript(
        `window.localStorage.setItem("rt-pf-mock-roles", ${JSON.stringify(JSON.stringify(roles))})`,
      );
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await login(page, "registrar@demo.example");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await page.evaluate(
        `window.__rtMockPushNotification?.(${JSON.stringify({
          tab: "clients",
          title: "Новый запрос с сайта",
          object: { kind: "lead", number: "L-2050", path: "/crm/leads?lead=L-2050" },
        })})`,
      );

      // потока подсказок у роли без очереди нет, опрос редкий: возврат во вкладку просит данные, устаревшие за 5 с
      await page.waitForTimeout(5_500);
      await page.evaluate(`document.dispatchEvent(new Event("visibilitychange"))`);
      const bell = page.getByRole("button", { name: /^Центр уведомлений/ });
      await expect(bell).toBeVisible({ timeout: 15_000 });
      await bell.click();
      const center = page.getByRole("dialog", { name: "Центр уведомлений" });
      await expect(center.getByText(/Новый запрос с сайта/)).toBeVisible({ timeout: 15_000 });
      await expect(center.getByText("Новых уведомлений нет")).toHaveCount(0);
      await expectNoViolations(page, "колокольчик без очереди");
      const dir = process.env["E2E_SCREENSHOT_DIR"];
      if (dir) await page.screenshot({ path: `${dir}/bell-${String(width)}.png`, fullPage: true });
      await page.keyboard.press("Escape");

      await page.goto("/me");
      const section = page.getByRole("region", { name: "Уведомления" });
      await expect(section.getByText(/сигналы о лидах идут письмом и в колокольчик/)).toBeVisible();
      await expect(section.getByRole("switch", { name: "Лиды, которые ждут меня" })).toBeEnabled();
      await expect(section.getByRole("switch", { name: /^Решения:/ })).toBeDisabled();
      await expectNoViolations(page, "профиль без Telegram");
      if (dir) await section.screenshot({ path: `${dir}/profile-${String(width)}.png` });
    });
  }
});
