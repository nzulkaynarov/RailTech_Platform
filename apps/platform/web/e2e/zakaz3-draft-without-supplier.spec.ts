import { expect, test } from "@playwright/test";

import { chooseOrAddAddressee } from "./support/fields";
import { companyYear, loginAndWait, settledScreenshot, spaGoto } from "./support/app";
import { expectNoViolations } from "./support/axe";

// ЗАКАЗ-3: принятое КП заводит черновик «Поставщик не выбран» для строк без предложения партнёра (цена введена вручную).
// В моках такой черновик — заказ с supplierId 0 (в ответе supplier = null). Снимки 1512 и 390 и axe — docs/screens/manualprice.
const NEW_ORDER = `ЗП-${String(companyYear())}-030`;
const WIDTHS = [1512, 390] as const;

for (const width of WIDTHS) {
  test(`черновик «Поставщик не выбран»: список, карточка, выбор поставщика (${String(width)})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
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
    await create
      .getByRole("textbox", { name: "Цена партнёра за единицу, строка 1" })
      .fill("185000");
    await create.getByRole("button", { name: "Создать черновик" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: `Заказ партнёру ${NEW_ORDER}` }),
    ).toBeVisible();

    // как после принятия КП: у черновика нет поставщика
    await page.evaluate(`(() => {
      const key = "rt-pf-mock-stock-v1";
      const state = JSON.parse(window.localStorage.getItem(key));
      for (const order of state.orders) if (order.number === ${JSON.stringify(NEW_ORDER)}) {
        order.supplierId = 0;
        for (const line of order.lines) line.lineId = 1; // цена строки — закупка из расчёта
      }
      window.localStorage.setItem(key, JSON.stringify(state));
    })()`);
    await page.reload(); // кэш запросов не должен помнить заказ с поставщиком

    await spaGoto(page, "/erp/stock?view=orders");
    await expect(page.getByText("Поставщик не выбран").first()).toBeVisible();
    await expectNoViolations(page, "список заказов, черновик без поставщика");
    await settledScreenshot(page, "orders-list-no-supplier");

    await spaGoto(page, `/erp/stock/${NEW_ORDER}`);
    await expect(page.getByText("Поставщик не выбран").first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Выбрать поставщика" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Отправить партнёру" })).toHaveCount(0);
    await expect(page.getByText("из расчёта").first()).toBeVisible();
    await expectNoViolations(page, "черновик без поставщика");
    await settledScreenshot(page, "order-draft-no-supplier");

    await page.getByRole("button", { name: "Выбрать поставщика" }).click();
    const edit = page.getByRole("dialog");
    await chooseOrAddAddressee(page, "ООО «Вымышленная Сталь»", "Поставщик");
    await expectNoViolations(page, "«Выбрать поставщика»");
    await settledScreenshot(page, "order-choose-supplier");
    await edit.getByRole("button", { name: "Сохранить" }).click();
    await expect(page.getByRole("button", { name: "Выбрать поставщика" })).toHaveCount(0);
    await expect(page.getByText("ООО «Вымышленная Сталь»").first()).toBeVisible();
    await settledScreenshot(page, "order-supplier-chosen");
  });
}
