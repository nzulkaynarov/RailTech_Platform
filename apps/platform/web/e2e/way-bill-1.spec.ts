import { type Page, expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// WAY-BILL-1: окно «Отправка» акта называет выход — «получателей нет» ведёт в карточку контрагента, отказ по праву
// называет, кто может. MSW; снимки 1440/390 и axe — docs/screens/way-bill-1/.
const WIDTHS = [1440, 390] as const;
const NUMBER = "ПР-2026-097";

async function openWindow(page: Page, flag: string): Promise<void> {
  await page.evaluate(`window.localStorage.setItem("rt-pf-mock-act-delivered", "on")`);
  await page.evaluate(`window.localStorage.setItem("${flag}", "on")`);
  await spaGoto(page, `/eds/projects/${encodeURIComponent(NUMBER)}`);
  await page
    .getByRole("region", { name: "Документы проекта" })
    .getByRole("button", { name: /^Отправить повторно акт/ })
    .click();
}

/** Ничего не выходит за окно и не обрезано по ширине. */
async function fits(page: Page): Promise<void> {
  const overflow = await page
    .getByRole("dialog")
    .evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

for (const width of WIDTHS) {
  test(`окно акта: получателей нет — ссылка в карточку, ${String(width)} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "accountant@demo.example");
    await openWindow(page, "rt-pf-mock-act-nobody");
    const dialog = page.getByRole("dialog");
    const link = dialog.getByRole("link", { name: "Добавить человека контрагента" });
    await expect(link).toBeVisible();
    await fits(page);
    await settledScreenshot(page, "window-no-recipients");
    await expectNoViolations(page, "окно акта: получателей нет");
    await link.click();
    await expect(page).toHaveURL(/\/crm\/clients\?partner=1003/);
    await expect(dialog.getByText("Получателей нет")).toHaveCount(0);
  });

  test(`окно акта: нет права — кто может, ${String(width)} px`, async ({ page, isMobile }) => {
    test.skip(isMobile, "ширины задаются здесь");
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "accountant@demo.example");
    await openWindow(page, "rt-pf-mock-act-window-forbidden");
    const dialog = page.getByRole("dialog");
    await expect(
      dialog.getByText(
        "У вас нет такой возможности. Это могут: Дарья Директорова, Борис Счётов. Попросите кого-то из них отправить документ.",
      ),
    ).toBeVisible();
    await fits(page);
    await settledScreenshot(page, "window-forbidden");
    await expectNoViolations(page, "окно акта: нет права");
  });
}
