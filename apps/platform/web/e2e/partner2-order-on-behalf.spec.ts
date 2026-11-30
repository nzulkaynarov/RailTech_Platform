import { expect, test, type Page } from "@playwright/test";

import { companyYear, loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption, chooseOrAddAddressee, fillDate } from "./support/fields";

// ПАРТНЁР-ЗА-2: у партнёра открыт Кабинет, а «Партнёр подтвердил» и «Партнёр отгрузил» всё равно записывает сотрудник —
// с источником; карточка показывает дату, источник и кто записал. Снимки 1512 и 390 и axe — E2E_SCREENSHOT_DIR.
const ORDER = `ЗП-${String(companyYear())}-030`;

async function sentOrderOfCabinetPartner(page: Page, width: number): Promise<void> {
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
      if (order) order.cabinetPartner = true;
      window.localStorage.setItem(key, JSON.stringify(state));
    })()`,
  );
  await page.reload();
  await expect(
    page.getByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
  ).toBeVisible();
}

for (const width of [1512, 390] as const) {
  test(`партнёр с Кабинетом: подтверждение и отгрузку записывает сотрудник (${String(width)})`, async ({
    page,
  }) => {
    await sentOrderOfCabinetPartner(page, width);
    await expect(page.getByRole("button", { name: "Партнёр подтвердил" })).toBeVisible();
    await settledScreenshot(page, "order-sent-cabinet");
    await expectNoViolations(page, `заказ партнёра с Кабинетом, ${String(width)}`);

    await page.getByRole("button", { name: "Партнёр подтвердил" }).click();
    const confirm = page.getByRole("dialog", { name: `Партнёр подтвердил заказ ${ORDER}` });
    const submit = confirm.getByRole("button", { name: "Подтвердить" });
    await expect(submit).toBeDisabled();
    await chooseOption(confirm.getByLabel("Как партнёр подтвердил"), "телефон");
    await confirm.getByRole("textbox", { name: "Кто у партнёра" }).fill("Иванов И.");
    await confirm.getByRole("textbox", { name: "Комментарий" }).fill("обещал к пятнице");
    await expect(submit).toBeEnabled();
    await settledScreenshot(page, "confirm-dialog");
    await expectNoViolations(page, `окно подтверждения, ${String(width)}`);
    await submit.click();
    await expect(page.getByText("Заказ подтверждён")).toBeVisible();

    await page.getByRole("button", { name: "Партнёр отгрузил" }).click();
    const ship = page.getByRole("dialog", { name: `Партнёр отгрузил заказ ${ORDER}` });
    const record = ship.getByRole("button", { name: "Записать" });
    await expect(record).toBeDisabled();
    await ship.getByRole("textbox", { name: "Накладная" }).fill("ТН-2026-77");
    await ship.getByRole("textbox", { name: "Перевозчик" }).fill("Быстрая доставка");
    await ship.getByRole("textbox", { name: "Трек-номер" }).fill("BD-1000234");
    await fillDate(ship.getByLabel("Дата отгрузки"), "2099-01-05");
    await chooseOption(ship.getByLabel("Как партнёр сообщил"), "мессенджер");
    await ship.getByRole("textbox", { name: "Кто у партнёра" }).fill("Сидоров С.");
    await ship.getByRole("textbox", { name: "Комментарий" }).fill("ждёт машину");
    await expect(record).toBeEnabled();
    await settledScreenshot(page, "ship-dialog");
    await expectNoViolations(page, `окно отгрузки, ${String(width)}`);
    await record.click();
    await expect(page.getByText("Отгрузка записана")).toBeVisible();

    // на 390 «Сведения» свёрнуты в панель — строки карточки видны на широком экране
    if (width === 1512) {
      await expect(page.getByText(/Телефон · сообщил Иванов И\. · записал/)).toBeVisible();
      await expect(
        page.getByText(
          /ТН-2026-77 · 05\.01\.2099 · Мессенджер · сообщил Сидоров С\., \d{2}\.\d{2}\.\d{4} · записал/,
        ),
      ).toBeVisible();
    }
    await settledScreenshot(page, "card-after-both");
    await expectNoViolations(page, `карточка после подтверждения и отгрузки, ${String(width)}`);
  });
}
