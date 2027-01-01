import { type Page, expect, test } from "@playwright/test";

import { expectNoViolations } from "./support/axe";
import { loginAndWait } from "./support/app";

// SEND-TRUE-1: письмо сначала «в отправке»; отказ почтового сервера виден на письме, в карточке сотрудника и в колокольчике
const REFUSED = "rt-pf-mock-mail-refused";
const dir = process.env["E2E_SCREENSHOT_DIR"];
const WIDTHS = [1512, 390];

async function shot(page: Page, name: string, width: number) {
  if (dir) await page.screenshot({ path: `${dir}/${name}-${String(width)}.png` });
}

for (const width of WIDTHS) {
  test(`письмо в отправке и не доставлено, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await loginAndWait(page, "manager@demo.example");
    await page.goto("/crm/leads?lead=L-2081&panel=open&tab=dialog");
    await page.getByRole("button", { name: "Взять", exact: true }).click();
    const editor = page.getByRole("textbox", { name: "Сообщение клиенту" });
    await editor.click();
    await page.keyboard.type("Прайс пришлём сегодня");
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
    const state = page.getByText("Поставлено в отправку", { exact: true });
    await expect(state).toBeVisible();
    await state.scrollIntoViewIfNeeded();
    await shot(page, "reply-queued", width);

    await page.evaluate((key) => {
      window.localStorage.setItem(key, "1");
    }, REFUSED);
    await page.reload();
    await editor.click();
    await page.keyboard.type("Цены во вложении");
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
    const failed = page.getByText("Не доставлено. Такого почтового ящика нет", { exact: true });
    await expect(failed).toBeVisible();
    await failed.scrollIntoViewIfNeeded();
    await shot(page, "reply-failed", width);
    await expectNoViolations(page, `SEND-TRUE-1 ${String(width)}`);
    await page.getByRole("button", { name: "Отправить ещё раз" }).click();
    await expect(page.getByRole("button", { name: "Отправить ещё раз" })).toHaveCount(0);
    await shot(page, "reply-resent", width);
  });

  test(`приглашение не доставлено и колокольчик, ${String(width)} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript((key) => {
      window.localStorage.setItem(key, "1");
    }, REFUSED);
    await loginAndWait(page, "admin@demo.example");
    await page.goto("/admin/org/u-demo-new");
    const failed = page.getByText("Приглашение · Не доставлено. Почтовый сервер его не принял", {
      exact: true,
    });
    await expect(failed).toBeVisible();
    await failed.scrollIntoViewIfNeeded();
    await shot(page, "invite-failed", width);
    await expectNoViolations(page, `SEND-TRUE-1 ${String(width)}`);

    await page.getByRole("button", { name: /Центр уведомлений/ }).click();
    const note = page.getByRole("link", { name: /Приглашение не доставлено/ }).first();
    await expect(note).toBeVisible();
    await shot(page, "bell", width);
    await note.click();
    await expect(page).toHaveURL(/\/admin\/org\/u-demo-new/);

    await page.getByRole("button", { name: "Отправить ещё раз" }).click();
    const queued = page.getByText("Приглашение · Поставлено в отправку", { exact: true });
    await expect(queued).toBeVisible();
    await queued.scrollIntoViewIfNeeded();
    await shot(page, "invite-queued", width);
  });
}
