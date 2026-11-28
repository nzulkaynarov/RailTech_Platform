import { expect, test } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee, fillDate } from "./support/fields";

// СНАБ-2: заказ из дефицита заявки — строки называют для партнёра прямо в окне отправки.
// Снимки 1512 и 390 и axe — docs/screens/snab2.
const ORDER = `ЗП-${String(new Date().getFullYear())}-030`;

for (const width of [1512, 390] as const) {
  test(`заказ из дефицита: «Как назвать партнёру» в окне отправки (${String(width)})`, async ({
    page,
  }) => {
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
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
    ).toBeVisible();
    // как у заказа «На дефицит заявки»: название строки — слова клиента, партнёру его надо назвать
    await page.evaluate(
      `(() => {
        const key = "rt-pf-mock-stock-v1";
        const state = JSON.parse(window.localStorage.getItem(key) ?? "{}");
        const order = state.orders.find((o) => o.number === ${JSON.stringify(ORDER)});
        if (order) {
          for (const line of order.lines) {
            line.needsName = true;
            line.name = "Стрелка для объекта клиента";
          }
        }
        window.localStorage.setItem(key, JSON.stringify(state));
      })()`,
    );
    await page.reload();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Отправить партнёру" }).click();
    const dialog = page.getByRole("dialog", { name: /^Отправить заказ .* партнёру$/ });
    await expect(dialog.getByRole("heading", { name: "Как назвать партнёру" })).toBeVisible();
    const field = dialog.getByRole("textbox", { name: "Как назвать партнёру, строка 1" });
    await expect(field).toHaveValue("");
    await expect(
      dialog.getByText("В заявке: «Стрелка для объекта клиента». Партнёру эти слова не уходят."),
    ).toBeVisible();
    await settledScreenshot(page, "send-names");
    await expectNoViolations(page, `окно отправки, строки к названию, ${String(width)}`);
    expect(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")).toBe(
      true,
    );

    await dialog.getByRole("button", { name: "Отправить письмо" }).click();
    await expect(field).toHaveAttribute("aria-invalid", "true");
    await expect(dialog.getByText("Укажите, как назвать строки партнёру.")).toBeVisible();
    await settledScreenshot(page, "send-names-refused");
    await expectNoViolations(page, `окно отправки после отказа, ${String(width)}`);

    await field.fill("Скрепление рельсовое КБ-65");
    await dialog.getByRole("button", { name: "Отправить письмо" }).click();
    await expect(
      page.getByText(/^Заказ оформлен\. Письмо партнёру — в очереди почты/),
    ).toBeVisible();
  });
}
