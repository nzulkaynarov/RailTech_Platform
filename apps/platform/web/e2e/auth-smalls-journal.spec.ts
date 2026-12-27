import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import {
  loginAndWait,
  openAvatarMenu,
  settledScreenshot,
  spaGoto,
  waitForMotionEnd,
} from "./support/app";

// AUTH-SMALLS-1: the journal names every action in words, also the ones of sign-in with a code.
// Screenshots at 1512, 1280 and 390 px: `E2E_SCREENSHOT_DIR=docs/screens/auth-smalls-1`.
const WORDS = [
  ["auth.second_factor_failed", "Неверный код при входе"],
  ["auth.second_factor_enabled", "Включил вход с кодом"],
  ["auth.second_factor_setup", "Начал настройку входа с кодом"],
  ["auth.enrollment_required", "Вход остановлен: нужно настроить код"],
  ["auth.step_up", "Подтвердил действие кодом"],
  ["auth.step_up_failed", "Неверный код при подтверждении действия"],
  ["inbound_mail.take", "Взял письмо в работу"],
  ["future.thing", "Действие в системе"],
] as const;

const ENTRIES = WORDS.map(([action], index) => ({
  id: String(200 - index),
  at: `2026-10-26T0${String(9 - index)}:15:00Z`,
  actor_type: "user",
  actor_id: "u-demo-admin",
  actor_name: "Демо Админов",
  action,
  entity_type: "user",
  entity_id: "u-demo-manager",
  ip: "10.20.0.12",
}));

test.describe("История: every action in words", () => {
  test.skip(({ isMobile }) => isMobile, "the test sets the widths");

  for (const width of [1512, 1280, 390] as const) {
    test(`words instead of codes at ${String(width)} px, axe 0`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await loginAndWait(page, "admin@demo.example");
      await page.evaluate((items) => {
        window.localStorage.setItem("rt-pf-mock-audit", items);
      }, JSON.stringify(ENTRIES));
      await spaGoto(page, "/admin/audit");
      for (const [code, words] of WORDS) {
        await expect(page.getByRole("link", { name: `Открыть запись: ${words},` })).toBeVisible();
        await expect(page.getByText(code)).toHaveCount(0);
      }
      await waitForMotionEnd(page);
      const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
      expect(results.violations.map((v) => v.id)).toEqual([]);
      await settledScreenshot(page, "journal-ru");

      // The code of an action without a word is kept in the entry, for the one who asks why.
      await spaGoto(page, `/admin/audit?entry=${String(200 - WORDS.length + 1)}&panel=open`);
      const side = page.locator("#pf-context-panel");
      await expect(
        side.getByRole("heading", { level: 3, name: "Действие в системе" }),
      ).toBeVisible();
      await expect(side.getByText("future.thing")).toBeVisible();
      await settledScreenshot(page, "journal-entry-unknown-ru");
    });
  }

  test("words in Uzbek at 1512 px", async ({ page }) => {
    await page.setViewportSize({ width: 1512, height: 900 });
    await loginAndWait(page, "admin@demo.example");
    await openAvatarMenu(page);
    await page.getByRole("menuitem", { name: "Özbekça" }).click();
    await expect(page.locator("html")).toHaveAttribute("lang", "uz");
    await page.evaluate((items) => {
      window.localStorage.setItem("rt-pf-mock-audit", items);
    }, JSON.stringify(ENTRIES));
    await spaGoto(page, "/admin/audit");
    await expect(page.getByRole("table").getByText("Kirişda notöğri kod")).toBeVisible();
    await expect(page.getByRole("table").getByText("Tizimdagi amal")).toBeVisible();
    for (const [code] of WORDS) await expect(page.getByText(code)).toHaveCount(0);
    await settledScreenshot(page, "journal-uz");
  });
});
