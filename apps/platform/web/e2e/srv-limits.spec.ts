import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// SRV-LIMITS-2 on MSW: a page's main read put off by the backend says the reason and the wait, and the screen reads
// again by itself. Screenshots go to E2E_SCREENSHOT_DIR (docs/screens/srv-limits-2).
const WIDTHS = [1512, 1280, 390, 1920] as const;
const TITLE = "Слишком много запросов за минуту";

async function throttle(page: Page, path: string, seconds: number): Promise<void> {
  await page.evaluate(`window.__rtMockThrottle?.(${JSON.stringify(path)}, ${String(seconds)})`);
}

for (const width of WIDTHS) {
  test(`«Проекты», ${String(width)} px: причина и ожидание, затем список сам`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "director@demo.example");
    await throttle(page, "/api/v1/eds/projects", 6);
    await spaGoto(page, "/eds/projects");
    const notice = page.getByRole("status").filter({ hasText: TITLE });
    await expect(notice).toBeVisible();
    await expect(page.getByRole("button", { name: "Повторить" })).toHaveCount(0);
    await settledScreenshot(page, "projects-wait");
    await expectNoViolations(page, "projects-wait");
    await expect(notice).toHaveCount(0, { timeout: 20_000 });
    await expect(page.getByRole("link", { name: /ПР-/ }).first()).toBeVisible();
  });
}
