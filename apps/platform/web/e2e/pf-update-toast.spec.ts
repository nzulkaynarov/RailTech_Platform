import { expect, test } from "@playwright/test";

import { login, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// PF-UPDATE-TOAST: окно «Платформа обновлена» не закрывает рабочую область и уходит само (E2E_SCREENSHOT_DIR — снимки).
const SCREENS = [
  { path: "/admin/notifications", name: "notifications" },
  { path: "/admin/integrations", name: "integrations" },
] as const;

for (const width of [1440, 390] as const) {
  const tag = width === 390 ? " @mobile" : "";
  test(`окно «Платформа обновлена» уходит само, ${String(width)}${tag}`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.goto("/login");
    await page.evaluate('window.localStorage.setItem("rt-pf-mock-whats-new", "pending")');
    await login(page, "admin@demo.example");
    await expect(page).toHaveURL(/\/(dashboard|admin)\//);
    const notice = page.getByRole("region", { name: "Платформа обновлена" });
    for (const screen of SCREENS) {
      await spaGoto(page, screen.path);
      await expect(page).toHaveURL(new RegExp(`${screen.path}$`));
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      if (await notice.isVisible()) {
        await waitForMotionEnd(page);
        await settledScreenshot(page, `${screen.name}-${String(width)}`);
      }
    }
    await expect(notice).toBeHidden({ timeout: 15_000 });
  });
}
