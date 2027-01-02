import { type Page, expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait } from "./support/app";

// SEND-TRUE-2: письмо со счётом, актом и решением по карточке говорит о себе на самом объекте
const REFUSED = "rt-pf-mock-mail-refused";
const NOBODY = "rt-pf-mock-no-partner-contacts";
const dir = process.env["E2E_SCREENSHOT_DIR"];
const WIDTHS = [1512, 1280, 390];

async function shot(page: Page, name: string, width: number) {
  if (dir) await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
}

for (const width of WIDTHS) {
  test(`счёт и акт не дошли, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript((key) => {
      window.localStorage.setItem(key, "1");
    }, REFUSED);
    await loginAndWait(page, "accountant@demo.example");

    await page.goto(`/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
    const invoice = page.getByText(/Письмо со счётом · Не дошло/).first();
    await expect(invoice).toBeVisible();
    await invoice.scrollIntoViewIfNeeded();
    await shot(page, "project-invoice", width);
    const act = page.getByText(/Письмо с актом · Не дошло/).first();
    await act.scrollIntoViewIfNeeded();
    await expect(act).toBeVisible();
    await shot(page, "project-act", width);
    await expectNoViolations(page, `SEND-TRUE-2 project ${String(width)}`);

    await page.goto("/eds/payments/146");
    const sheet = page.getByText(/Письмо со счётом · Не дошло/);
    await expect(sheet).toBeVisible();
    await sheet.scrollIntoViewIfNeeded();
    await shot(page, "invoice-sheet", width);
    await expectNoViolations(page, `SEND-TRUE-2 sheet ${String(width)}`);
  });

  test(`решение по карточке не дошло и писать некому, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript((key) => {
      window.localStorage.setItem(key, "1");
    }, REFUSED);
    await loginAndWait(page, "supply@demo.example");

    await page.goto("/erp/catalog?review=waiting&item=6");
    await page.getByRole("button", { name: "Вернуть партнёру" }).click();
    await page.getByLabel("Общий комментарий").fill("Нет фото");
    await page.getByRole("button", { name: "Вернуть", exact: true }).click();
    const state = page.getByText(/Не дошло\. Такого почтового ящика нет/);
    await expect(state).toBeVisible();
    await state.scrollIntoViewIfNeeded();
    await shot(page, "card-refused", width);
    await expectNoViolations(page, `SEND-TRUE-2 card ${String(width)}`);

    await page.evaluate((key) => {
      window.localStorage.setItem(key, "1");
    }, NOBODY);
    await page.goto("/erp/catalog?review=waiting&item=7");
    await page.getByRole("button", { name: "Вернуть партнёру" }).click();
    const note = page.getByTestId("partner-unreachable").last();
    await expect(note).toBeVisible();
    await shot(page, "card-nobody", width);
    await expectNoViolations(page, `SEND-TRUE-2 nobody ${String(width)}`);
  });
}
