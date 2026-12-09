import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// GUEST-TRUTH на MSW, 1440 и 390 px, axe WCAG 2.1 AA: у клиента, которого в кабинет не звали, карточка пишет «По ссылке
// клиент видит», а не «В кабинете клиента». Снимки — в E2E_SCREENSHOT_DIR, если он задан.
for (const width of [1440, 390] as const) {
  test(`карточка клиента без приглашения: «по ссылке», не «в кабинете» (${String(width)})`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширину задаёт сам спек");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/clients/3?panel=open&tab=card");
    await expect(page.getByRole("region", { name: "Заявки и проекты" })).toContainText(
      "В кабинете клиента",
    );
    // клиента в кабинет не звали: приглашения нет, ERP его в кабинете не видит
    await page.evaluate(`(() => {
      for (const key of Object.keys(window.localStorage)) {
        const raw = window.localStorage.getItem(key);
        if (!raw || !raw.includes('"clients"') || !raw.includes('"invitation"')) continue;
        const state = JSON.parse(raw);
        const card = state.clients.find((item) => item.id === 3);
        if (card) {
          card.invitation = null;
          card.in_cabinet = false;
        }
        window.localStorage.setItem(key, JSON.stringify(state));
      }
    })()`);
    await page.reload();
    const requests = page.getByRole("region", { name: "Заявки и проекты" });
    await expect(requests).toContainText("По ссылке клиент видит");
    await expect(requests).not.toContainText("В кабинете клиента");
    await requests.scrollIntoViewIfNeeded();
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
        path: `${dir}/client-card-no-cabinet-${String(width)}.png`,
        fullPage: true,
      });
    }
  });
}
