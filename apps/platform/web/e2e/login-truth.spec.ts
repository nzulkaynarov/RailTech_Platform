import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// LOGIN-TRUTH на MSW, 1440 и 390 px, axe WCAG 2.1 AA: контакт входил в кабинет сам, а записи приглашения CRM нет —
// блок приглашения пишет дату входа, без «не отправлялось» и «Отправить ещё раз». Снимки — в E2E_SCREENSHOT_DIR.
for (const width of [1440, 390] as const) {
  test(`карточка клиента: контакт входил сам — дата входа вместо «не отправлялось» (${String(width)})`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширину задаёт сам спек");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/clients/7?panel=open&tab=card");
    const invitation = page.getByRole("region", { name: "Приглашение в кабинет" });
    await expect(invitation).toContainText("не отправлялось");
    await page.evaluate(`(() => {
      for (const key of Object.keys(window.localStorage)) {
        const raw = window.localStorage.getItem(key);
        if (!raw || !raw.includes('"clients"') || !raw.includes('"invitation"')) continue;
        const state = JSON.parse(raw);
        const card = state.clients.find((item) => item.id === 7);
        if (card) {
          card.in_cabinet = true;
          card.cabinet_last_login_at = "2026-12-07T09:30:00+00:00";
        }
        window.localStorage.setItem(key, JSON.stringify(state));
      }
    })()`);
    await page.reload();
    await expect(invitation).toContainText("Входил в кабинет сам");
    await expect(invitation).not.toContainText("не отправлялось");
    await expect(invitation.getByRole("button")).toHaveCount(0);
    await invitation.scrollIntoViewIfNeeded();
    expect(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")).toBe(
      true,
    );

    await waitForMotionEnd(page);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(results.violations.map((v) => v.id)).toEqual([]);
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir) {
      await page.waitForTimeout(400);
      await page.screenshot({
        path: `${dir}/client-card-signed-in-${String(width)}.png`,
        fullPage: true,
      });
    }
  });
}
