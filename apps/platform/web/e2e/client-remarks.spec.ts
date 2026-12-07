import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";

// КЛИЕНТ-ЗАМЕЧАНИЯ: клиент без Кабинета сообщил замечания к договору, отказ от продления или новые реквизиты письмом
// или по телефону — сотрудник вносит их «со слов»: канал, кто у клиента, когда. Снимки 1440 и 390 px и axe (WCAG 2.1 AA).
const WIDTHS = [1440, 390] as const;
const PR = (n: number) =>
  `/eds/projects/${encodeURIComponent(`ПР-2026-${String(n).padStart(3, "0")}`)}`;

async function viewport(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
}

for (const width of WIDTHS) {
  test(`замечания клиента к договору записывает сотрудник, ${String(width)} px`, async ({
    page,
  }) => {
    await viewport(page, width);
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, PR(105));
    const documents = page.getByRole("region", { name: "Документы проекта" });
    await documents.getByRole("button", { name: "Записать замечания клиента" }).click();
    const form = documents.getByRole("form", { name: "Замечания клиента к договору, со слов" });
    await form.getByRole("button", { name: "Записать замечания" }).click();
    await expect(form.getByText("Укажите, как клиент сообщил")).toBeVisible();
    await settledScreenshot(page, "remarks-form-empty");
    await expectNoViolations(page, `замечания клиента, пустая форма, ${String(width)}`);

    await chooseOption(form.getByLabel("Как клиент сообщил"), "почта");
    await form.getByLabel("Кто со стороны клиента").fill("Ш. Юсупов");
    await form.getByLabel("Замечания клиента").fill("Предоплата не больше 30 %, пеня без предела");
    await settledScreenshot(page, "remarks-form-filled");
    await expectNoViolations(page, `замечания клиента, заполнено, ${String(width)}`);
    await form.getByRole("button", { name: "Записать замечания" }).click();

    const block = documents.getByTestId("contract-remark");
    await expect(block.getByText("Предоплата не больше 30 %, пеня без предела")).toBeVisible();
    await expect(block.getByTestId("remark-on-behalf")).toContainText("Ш. Юсупов");
    await settledScreenshot(page, "remarks-recorded");
    await expectNoViolations(page, `замечания клиента записаны, ${String(width)}`);
  });

  test(`отказ клиента от продления записывает сотрудник, ${String(width)} px`, async ({ page }) => {
    await viewport(page, width);
    await loginAndWait(page, "accountant@demo.example");
    await spaGoto(page, PR(97));
    const term = page.getByTestId("contract-term");
    await term.getByRole("button", { name: "Записать отказ клиента от продления" }).click();
    const form = term.getByRole("form", { name: "Отказ клиента от продления, со слов" });
    await form.getByRole("button", { name: "Записать отказ" }).click();
    await expect(form.getByText("Укажите, как клиент сообщил")).toBeVisible();
    await settledScreenshot(page, "renewal-form-empty");
    await expectNoViolations(page, `отказ клиента от продления, пустая форма, ${String(width)}`);

    await chooseOption(form.getByLabel("Как клиент сообщил"), "бумага");
    await form.getByLabel("Кто со стороны клиента").fill("Каримов А.");
    await settledScreenshot(page, "renewal-form-filled");
    await form.getByRole("button", { name: "Записать отказ" }).click();

    await expect(term.getByTestId("term-declined-on-behalf")).toContainText("Каримов А.");
    await expect(
      term.getByRole("button", { name: "Записать: клиент вернул продление" }),
    ).toBeVisible();
    // A client refusal is reversed only as «со слов клиента», never by the company button.
    await expect(term.getByRole("button", { name: "Вернуть продление", exact: true })).toHaveCount(
      0,
    );
    await term.getByTestId("term-declined-on-behalf").scrollIntoViewIfNeeded();
    await settledScreenshot(page, "renewal-recorded");
    await expectNoViolations(page, `отказ клиента от продления записан, ${String(width)}`);
  });

  test(`новый счёт клиента со слов уходит бухгалтеру, ${String(width)} px`, async ({ page }) => {
    await viewport(page, width);
    await loginAndWait(page, "manager@demo.example");
    await spaGoto(page, "/crm/clients/3?panel=open&tab=card");
    await expect(page.getByRole("heading", { name: "ООО Ровно-Сервис Демо" })).toBeVisible();
    await page.getByRole("tab", { name: "Обзор" }).click();
    await expect(page.getByText("Банковские счета")).toBeVisible();
    await settledScreenshot(page, "account-card");

    await page.getByRole("button", { name: "Новый счёт со слов клиента" }).click();
    const sheet = page.getByRole("dialog", { name: "Новый счёт клиента" });
    await sheet.getByRole("button", { name: "Передать на проверку" }).click();
    await expect(sheet.getByText("Укажите, как клиент сообщил")).toBeVisible();
    await settledScreenshot(page, "account-sheet-empty");
    await expectNoViolations(page, `новый счёт клиента, пустая форма, ${String(width)}`);

    await chooseOption(sheet.getByLabel("Как клиент сообщил"), "телефон");
    await sheet.getByLabel("Кто у клиента").fill("Малика Юсупова");
    await sheet.getByLabel("Расчётный счёт").fill("20208000555566667777");
    await sheet.getByLabel("МФО").fill("00440");
    await sheet.getByLabel("Комментарий для проверки").fill("Звонила из бухгалтерии клиента");
    await settledScreenshot(page, "account-sheet-filled");
    await expectNoViolations(page, `новый счёт клиента, заполнено, ${String(width)}`);
    await sheet.getByRole("button", { name: "Передать на проверку" }).click();
    await expect(sheet).toBeHidden();
    await expect(page.getByText("Счёт передан на проверку")).toBeVisible();
    // отправитель видит свой счёт «На проверке», пока бухгалтер не решил
    const pending = page.getByTestId("counterparty-account-pending");
    await expect(pending).toContainText("На проверке");
    await expect(pending).toContainText("20208000555566667777");
    await expect(page.getByText("Счетов пока нет.")).toHaveCount(0);
    await expect(page.getByText("Счёт передан на проверку")).toHaveCount(0, { timeout: 15_000 });
    await settledScreenshot(page, "account-pending");
    await expectNoViolations(page, `счёт на проверке, ${String(width)}`);
  });
}
