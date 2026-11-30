import { expect, test, type Page } from "@playwright/test";

import { companyYear, loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption, chooseOrAddAddressee, fillDate } from "./support/fields";

// ЗАКАЗ-2: письмо не ушло — «Партнёр подтвердил» просит «Как партнёр получил заказ» (передан вручную), карточка пишет
// «передан вручную»; отмена просит причину и показывает её. Снимки 1512 и 390 и axe — E2E_SCREENSHOT_DIR.
const ORDER = `ЗП-${String(companyYear())}-030`;

async function sentOrderWithFailedMail(page: Page, width: number): Promise<void> {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
  await loginAndWait(page, "supply@demo.example");
  await spaGoto(page, "/erp/stock?view=orders");
  await page.getByRole("link", { name: "Создать заказ" }).click();
  const create = page.getByRole("main");
  await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Партнёр");
  await create.getByRole("button", { name: /^Строки/, expanded: false }).click();
  const product = create.getByRole("combobox", { name: "Товар, строка 1" });
  await product.click();
  await product.pressSequentially("перевод");
  await page.getByTitle(/Перевод стрелочный Р65 марки 1\/11/).click();
  await create.getByRole("spinbutton", { name: "Количество, строка 1" }).fill("4");
  await create.getByRole("textbox", { name: "Цена партнёра за единицу, строка 1" }).fill("250");
  await fillDate(create.getByLabel("Ожидаемая дата"), "2099-01-10");
  await create.getByRole("button", { name: "Создать черновик" }).click();
  await page.getByRole("button", { name: "Отправить партнёру" }).click();
  await page
    .getByRole("dialog", { name: `Отправить заказ ${ORDER} партнёру` })
    .getByRole("button", { name: "Отправить письмо" })
    .click();
  await expect(
    page.getByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
  ).toBeVisible();
  await page.evaluate(
    `(() => {
      const key = "rt-pf-mock-stock-v1";
      const state = JSON.parse(window.localStorage.getItem(key) ?? "{}");
      const order = state.orders.find((o) => o.number === ${JSON.stringify(ORDER)});
      if (order) order.mail = { state: "failed", reason: "unavailable" };
      window.localStorage.setItem(key, JSON.stringify(state));
    })()`,
  );
  await page.reload();
  await expect(
    page.getByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
  ).toBeVisible();
}

for (const width of [1512, 390] as const) {
  test(`заказ, письмо не ушло: «Партнёр подтвердил» — «Передан вручную» (${String(width)})`, async ({
    page,
  }) => {
    await sentOrderWithFailedMail(page, width);
    await page.getByRole("button", { name: "Партнёр подтвердил" }).click();
    const dialog = page.getByRole("dialog", { name: `Партнёр подтвердил заказ ${ORDER}` });
    await expect(
      dialog.getByText("Как партнёр получил и подтвердил заказ", { exact: true }),
    ).toBeVisible();
    await expect(dialog.getByText(/по почте/i)).toHaveCount(0);
    const submit = dialog.getByRole("button", { name: "Подтвердить" });
    await expect(submit).toBeDisabled();
    await settledScreenshot(page, "confirm-unsent");
    await expectNoViolations(page, `подтверждение неотправленного заказа, ${String(width)}`);
    await chooseOption(dialog.getByLabel("Как партнёр получил и подтвердил заказ"), "телефон");
    await dialog.getByRole("textbox", { name: "Кто у партнёра" }).fill("Иванов И.");
    await dialog.getByRole("textbox", { name: "Заметка" }).fill("по телефону");
    await settledScreenshot(page, "confirm-unsent-manual");
    await submit.click();
    await expect(page.getByText("Заказ подтверждён")).toBeVisible();
    // на 390 «Сведения» свёрнуты в панель — строка «Письмо партнёру» видна на широком экране
    if (width === 1512) await expect(page.getByText("Передан вручную · по телефону")).toBeVisible();
    await expect(page.getByText(/не отправлено/)).toHaveCount(0);
    await settledScreenshot(page, "card-handed-manually");
    if (width === 1512) {
      await page.getByRole("tab", { name: "История" }).click();
      await expect(page.getByText(/передан вручную: по телефону/)).toBeVisible();
      await page.getByRole("tab", { name: "Сведения" }).click();
    }
    await expectNoViolations(page, `карточка, передан вручную, ${String(width)}`);
  });

  test(`отмена заказа: причина обязательна и видна в плашке (${String(width)})`, async ({
    page,
  }) => {
    await sentOrderWithFailedMail(page, width);
    await page.getByRole("button", { name: "Отменить заказ" }).click();
    const dialog = page.getByRole("dialog", { name: `Отменить заказ ${ORDER}` });
    const submit = dialog.getByRole("button", { name: "Отменить заказ" });
    await expect(submit).toBeDisabled();
    await expect(dialog.getByText("Укажите причину отмены.")).toBeVisible();
    await settledScreenshot(page, "cancel-empty");
    await dialog.getByRole("textbox", { name: "Причина" }).fill("Партнёр снял товар с продажи");
    await settledScreenshot(page, "cancel-filled");
    await submit.click();
    await expect(
      page.getByText("Заказ отменён. Причина: Партнёр снял товар с продажи"),
    ).toBeVisible();
    await settledScreenshot(page, "cancelled-card");
    await expectNoViolations(page, `отменённый заказ, ${String(width)}`);
  });
}
