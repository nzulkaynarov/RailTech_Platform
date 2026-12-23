import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, waitForMotionEnd } from "./support/app";

// OUT-D на MSW, 1512 и 390 px, axe WCAG 2.1 AA: ссылка счёта получателю без почты не дошла — в карточке проекта у этого
// получателя «Не доставлено» с причиной и «Отправить повторно», которое открывает окно «Отправка».
const WIDTHS = [1512, 390] as const;

for (const width of WIDTHS) {
  test(`не доставлено: причина и повтор, ${String(width)} px`, async ({ page, isMobile }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await loginAndWait(page, "accountant@demo.example");
    await page.evaluate(`window.localStorage.setItem("rt-pf-mock-link-failed", "on")`);
    await spaGoto(page, `/eds/projects/${encodeURIComponent("ПР-2026-097")}`);

    const resend = page.getByRole("button", { name: "Отправить повторно", exact: true });
    await expect(page.getByText("Не доставлено: мессенджер не подключён.")).toBeVisible();
    await resend.scrollIntoViewIfNeeded();
    await waitForMotionEnd(page);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(results.violations.map((v) => v.id)).toEqual([]);
    await settledScreenshot(page, "undelivered");

    await resend.click();
    await expect(page.getByRole("dialog")).toBeVisible();
  });
}
