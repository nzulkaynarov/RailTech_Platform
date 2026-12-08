import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { loginAndWait, spaGoto, waitForMotionEnd } from "./support/app";

// CLIENT-TRUTH-2 на MSW: в панели одобрения КП у контакта с e-mail, которого нет в Кабинете, рядом с причиной —
// «Пригласить в Кабинет» (ссылка в карточку клиента). Снимки — в E2E_SCREENSHOT_DIR, если он задан.
for (const width of [1440, 390] as const) {
  test(`КП: контакт с e-mail вне Кабинета — подсказка «Пригласить в Кабинет» (${String(width)})`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширину задаёт сам спек");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "director@demo.example");
    await spaGoto(page, `/eds/drafts/${encodeURIComponent("КП-2026/116")}?panel=open&tab=approve`);

    const form = page.getByRole("form", { name: "Одобрение КП" });
    await expect(form).toBeVisible();
    const invite = form.getByRole("link", { name: "Пригласить в Кабинет" });
    await expect(invite).toBeVisible();
    await expect(invite).toHaveAttribute("href", /\/crm\/clients\?partner=1003/);
    await expect(invite).toHaveAttribute("href", /part=client/);
    await expect(invite).not.toHaveAttribute("href", /contact=/);
    await invite.scrollIntoViewIfNeeded();
    expect(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")).toBe(
      true,
    );

    await waitForMotionEnd(page);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(results.violations.map((v) => v.id)).toEqual([]);
    // клик ведёт на вкладку «Клиент» с приглашением, форма правки контакта закрыта
    await invite.click();
    await expect(page).toHaveURL(/part=client/);
    await expect(page.getByRole("button", { name: "Отправить ещё раз" })).toBeVisible();
    await expect(page.getByLabel("E-mail")).toHaveCount(0);
    const dir = process.env["E2E_SCREENSHOT_DIR"];
    if (dir) {
      await page.waitForTimeout(400);
      await page.screenshot({
        path: `${dir}/quote-invite-hint-${String(width)}.png`,
        fullPage: true,
      });
    }
  });
}
