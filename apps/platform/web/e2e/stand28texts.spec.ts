import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// STAND28-TEXTS F3–F5: договор без слов канала, строка «Отметки ставит» в исполнении, «Состояние» приёма почты.
// Обе ширины, axe, снимки в docs/screens/stand28texts/. F2 (Cabinet) — снимки с dev-сервера Cabinet и vitest.
const WIDTHS = [1440, 390] as const;

async function expectFits(page: Page, where: string): Promise<void> {
  const overflow = await page.evaluate<number>(
    "document.documentElement.scrollWidth - window.innerWidth",
  );
  expect(overflow, where).toBeLessThanOrEqual(0);
}

test.describe("тексты стенда 28", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`проект: договор без слов канала, исполнение · ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "manager@demo.example");
      await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-098")}`);
      await expect(page.getByRole("heading", { name: "Исполнение" })).toBeVisible();
      await expect(page.getByText("по ссылке или в Кабинете")).toBeHidden();
      await expectNoViolations(page, `проект ${String(width)}`);
      await expectFits(page, "проект");
      await settledScreenshot(page, "project");
    });

    test(`почта: «Состояние» приёма · ${String(width)}`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await loginAndWait(page, "admin@demo.example");
      await spaGoto(page, "/admin/mail");
      await expect(page.getByRole("heading", { name: "Приём: общий ящик (IMAP)" })).toBeVisible();
      await expect(page.getByText("Подключён", { exact: true })).toBeVisible();
      await expectNoViolations(page, `почта ${String(width)}`);
      await expectFits(page, "почта");
      await settledScreenshot(page, "mail");
    });
  }
});
