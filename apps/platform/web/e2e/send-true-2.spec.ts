import { type Locator, type Page, expect, test } from "@playwright/test";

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

/** Строка состояния письма вместе с кнопкой под ней — в середине кадра. */
async function centre(line: Locator) {
  await line.evaluate((element) => {
    element.scrollIntoView({ block: "center" });
  });
}

for (const width of WIDTHS) {
  test(`счёт и акт не дошли, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript((key) => {
      window.localStorage.setItem(key, "1");
    }, REFUSED);
    await loginAndWait(page, "accountant@demo.example");

    await page.goto(`/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
    const invoice = page.getByText(/Письмо со счётом.* · Не дошло/).first();
    await expect(invoice).toBeVisible();
    await invoice.scrollIntoViewIfNeeded();
    await shot(page, "project-invoice", width);
    const act = page.getByText(/Письмо с актом.* · Не дошло/).first();
    await act.scrollIntoViewIfNeeded();
    await expect(act).toBeVisible();
    await shot(page, "project-act", width);
    await expectNoViolations(page, `SEND-TRUE-2 project ${String(width)}`);

    // оплаченный счёт: отказ виден, повторить не зовёт
    await page.goto("/eds/payments/146");
    const paid = page.getByText(/Письмо со счётом.* · Не дошло/);
    await expect(paid).toBeVisible();
    await expect(page.getByRole("button", { name: "Отправить ещё раз" })).toHaveCount(0);
    await centre(paid);
    await shot(page, "invoice-sheet-paid", width);

    await page.goto("/eds/payments/147");
    const sheet = page.getByText(/Письмо со счётом.* · Не дошло/);
    await expect(sheet).toBeVisible();
    await centre(sheet);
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

// письмо поставлено в отправку и принято — с днём отправки рядом
const STATE = "rt-pf-mock-letter-state";
for (const [state, words] of [
  ["queued", "Поставлено в отправку"],
  ["sent", "Принято почтовым сервером"],
] as const) {
  for (const width of WIDTHS) {
    test(`письмо со счётом: ${state}, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.addInitScript(
        ([key, value]) => {
          window.localStorage.setItem(key, value);
        },
        [STATE, state] as const,
      );
      await loginAndWait(page, "accountant@demo.example");

      await page.goto(`/eds/projects/${encodeURIComponent("ПР-2026-097")}`);
      const line = page.getByText(new RegExp(`Письмо со счётом.* · ${words}`)).first();
      await expect(line).toBeVisible();
      await line.scrollIntoViewIfNeeded();
      await shot(page, `project-${state}`, width);
      await expectNoViolations(page, `SEND-TRUE-2 ${state} ${String(width)}`);
    });
  }
}
