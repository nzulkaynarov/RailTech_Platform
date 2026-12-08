import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption } from "./support/fields";

// ПАРТНЁР-ЗАМЕЧАНИЯ: партнёр без Кабинета сообщил замечания к договору и новые реквизиты письмом или по телефону —
// сотрудник вносит их «со слов»: канал, кто у партнёра, когда. Снимки 1440 и 390 px и axe (WCAG 2.1 AA).
const WIDTHS = [1440, 390] as const;
const LIST = "Очередь заявок кандидатов в партнёры";

async function viewport(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
}

for (const width of WIDTHS) {
  test(`замечания кандидата к договору записывает сотрудник, ${String(width)} px`, async ({
    page,
  }) => {
    await viewport(page, width);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/crm/clients?view=waiting");
    // Строки «Договор отправлен» не ждут решения сотрудника: смотрим весь список заявок.
    await page
      .getByRole("radiogroup", { name: "Фильтр заявок" })
      .getByText("Все заявки", { exact: true })
      .click();
    const list = page.getByRole(width === 390 ? "list" : "table", { name: LIST });
    const row = list
      .getByText("ООО «Восток Снаб»")
      .locator("xpath=ancestor::*[self::tr or self::li][1]");
    await expect(row.getByText("Ждём ответа кандидата")).toBeVisible();
    await settledScreenshot(page, "remarks-queue");

    const more = row.getByRole("button", { name: "Ещё" });
    await more.click();
    await page.getByRole("menuitem", { name: "Записать замечания партнёра" }).click();
    const modal = page.getByRole("dialog", {
      name: /Замечания партнёра к договору: ООО «Восток Снаб»/,
    });
    const submit = modal.getByRole("button", { name: "Записать" });
    await submit.click();
    await expect(modal.getByText("Укажите, как партнёр сообщил")).toBeVisible();
    await settledScreenshot(page, "remarks-modal-empty");
    await expectNoViolations(page, `замечания партнёра, пустая форма, ${String(width)}`);

    await chooseOption(modal.getByLabel("Как партнёр сообщил"), "почта");
    await modal.getByLabel("Замечания").fill("Срок оплаты 60 дней, п. 4.2 — без предоплаты");
    await settledScreenshot(page, "remarks-modal-filled");
    await expectNoViolations(page, `замечания партнёра, заполнено, ${String(width)}`);
    await submit.click();
    await expect(modal).toBeHidden();

    await expect(row.getByText(/Кандидат вернул: Срок оплаты 60 дней/)).toBeVisible();
    await expect(
      row.getByText(/Замечания записал .* со слов партнёра: почта, Алишер Умаров/),
    ).toBeVisible();
    await settledScreenshot(page, "remarks-recorded");
    await expectNoViolations(page, `замечания партнёра записаны, ${String(width)}`);
  });

  test(`договор — пакет из двух документов: замечание называет документ, ${String(width)} px`, async ({
    page,
  }) => {
    await viewport(page, width);
    await page.addInitScript(`window.localStorage.setItem("rt-pf-mock-package", "ready");`);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/crm/clients?view=waiting");
    // Строки «Договор отправлен» не ждут решения сотрудника: смотрим весь список заявок.
    await page
      .getByRole("radiogroup", { name: "Фильтр заявок" })
      .getByText("Все заявки", { exact: true })
      .click();
    const list = page.getByRole(width === 390 ? "list" : "table", { name: LIST });
    const row = list
      .getByText("ООО «Восток Снаб»")
      .locator("xpath=ancestor::*[self::tr or self::li][1]");
    await row.getByRole("button", { name: "Ещё" }).click();
    await page.getByRole("menuitem", { name: "Записать замечания партнёра" }).click();
    const modal = page.getByRole("dialog", {
      name: /Замечания партнёра к договору: ООО «Восток Снаб»/,
    });
    await chooseOption(modal.getByLabel("Как партнёр сообщил"), "почта");
    await modal.getByLabel("Замечания").fill("Тайна после окончания — 5 лет");
    await modal.getByRole("button", { name: "Записать" }).click();
    await expect(
      modal.getByText("Выберите документ, к которому относятся замечания"),
    ).toBeVisible();
    await settledScreenshot(page, "remarks-package-document");
    await expectNoViolations(page, `замечания партнёра, пакет, ${String(width)}`);

    await chooseOption(modal.getByLabel("Документ пакета"), "Соглашение о неразглашении");
    await modal.getByRole("button", { name: "Записать" }).click();
    await expect(modal).toBeHidden();
    await expect(row.getByText(/Кандидат вернул: Тайна после окончания/)).toBeVisible();
  });

  test(`новый счёт партнёра со слов уходит бухгалтеру, ${String(width)} px`, async ({ page }) => {
    await viewport(page, width);
    await loginAndWait(page, "supply@demo.example");
    await spaGoto(page, "/crm/clients?partner=2&panel=open&tab=card");
    await expect(page.getByRole("heading", { name: "АО «Южный Металл»" })).toBeVisible();
    await page.getByRole("tab", { name: "Обзор" }).click();
    await expect(page.getByText("Банковские счета")).toBeVisible();
    await settledScreenshot(page, "account-card");

    await page.getByRole("button", { name: "Новый счёт со слов партнёра" }).click();
    const sheet = page.getByRole("dialog", { name: "Новый счёт партнёра" });
    await sheet.getByRole("button", { name: "Передать на проверку" }).click();
    await expect(sheet.getByText("Укажите, как партнёр сообщил")).toBeVisible();
    await settledScreenshot(page, "account-sheet-empty");
    await expectNoViolations(page, `новый счёт партнёра, пустая форма, ${String(width)}`);

    await chooseOption(sheet.getByLabel("Как партнёр сообщил"), "телефон");
    await sheet.getByLabel("Кто у партнёра").fill("Малика Юсупова");
    await sheet.getByLabel("Расчётный счёт").fill("20208000555566667777");
    await sheet.getByLabel("МФО").fill("00440");
    await sheet.getByLabel("Комментарий для проверки").fill("Звонила из бухгалтерии партнёра");
    await settledScreenshot(page, "account-sheet-filled");
    await expectNoViolations(page, `новый счёт партнёра, заполнено, ${String(width)}`);
    await sheet.getByRole("button", { name: "Передать на проверку" }).click();
    await expect(sheet).toBeHidden();
    await expect(page.getByText("Счёт передан на проверку")).toBeVisible();
  });
}
