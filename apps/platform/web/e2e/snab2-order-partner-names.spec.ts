import { expect, test, type Page } from "@playwright/test";

import { loginAndWait, settledScreenshot, spaGoto, companyYear } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOrAddAddressee, fillDate } from "./support/fields";

// СНАБ-2: заказ из дефицита заявки — строки называют для партнёра прямо в окне отправки.
// Снимки 1512 и 390 и axe — docs/screens/snab2.
const ORDER = `ЗП-${String(companyYear())}-030`;

const LONG =
  "Контактор трёхполюсный переменного тока 25 А с катушкой 230 В и дополнительным блоком контактов для щита управления насосной станцией заказчика";

/** Создаёт черновик заказа партнёру и делает его строки «словами клиента» (как у заказа «На дефицит заявки»). */
async function openSendDialog(page: Page, width: 1512 | 390, words: string[]) {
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
  // у строк слова клиента вместо названия: размножаем единственную строку до нужного числа и переименовываем
  await page.evaluate(
    `(() => {
      const key = "rt-pf-mock-stock-v1";
      const words = ${JSON.stringify(words)};
      const state = JSON.parse(window.localStorage.getItem(key) ?? "{}");
      const order = state.orders.find((o) => o.number === ${JSON.stringify(ORDER)});
      if (order) {
        const base = order.lines[0];
        order.lines = words.map((name, i) => {
          if (i > 0) state.nextId += 1;
          return { ...base, id: i === 0 ? base.id : state.nextId, name, needsName: true };
        });
      }
      window.localStorage.setItem(key, JSON.stringify(state));
    })()`,
  );
  await page.reload();
  await expect(
    page.getByRole("heading", { level: 1, name: `Заказ партнёру ${ORDER}` }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Отправить партнёру" }).click();
  return page.getByRole("dialog", { name: /^Отправить заказ .* партнёру$/ });
}

for (const width of [1512, 390] as const) {
  test(`заказ из дефицита: «Как назвать партнёру» в окне отправки (${String(width)})`, async ({
    page,
  }) => {
    const dialog = await openSendDialog(page, width, ["Контактор для щита заказчика"]);
    await expect(dialog.getByRole("heading", { name: "Как назвать партнёру" })).toBeVisible();
    // заголовок не заходит под крестик
    const title = await dialog.locator(".ant-modal-title").boundingBox();
    const cross = await dialog.locator(".ant-modal-close").boundingBox();
    expect(title && cross && title.x + title.width <= cross.x).toBe(true);
    const field = dialog.getByRole("textbox", { name: "Как назвать партнёру, строка 1" });
    await expect(field).toHaveValue("");
    await expect(dialog.getByText("В заявке: «Контактор для щита заказчика»")).toBeVisible();
    // одна строка — «Подставить все» не нужно
    await expect(dialog.getByRole("button", { name: "Подставить все" })).toHaveCount(0);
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

    await dialog.getByRole("button", { name: "Подставить" }).click();
    await expect(field).toHaveValue("Контактор для щита заказчика");
    // ЗАКАЗ-2: названия вписаны — красная плашка отказа не висит
    await expect(dialog.getByText("Укажите, как назвать строки партнёру.")).toBeHidden();
    await settledScreenshot(page, "send-names-filled");
    await field.fill("Контактор КМ-25");
    await dialog.getByRole("button", { name: "Отправить письмо" }).click();
    await expect(
      page.getByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
    ).toBeVisible();
  });

  test(`заказ с 13 строками и длинными названиями: список прокручивается, кнопки на виду (${String(width)})`, async ({
    page,
  }) => {
    const words = Array.from({ length: 13 }, (_, i) =>
      i % 3 === 0 ? LONG : `Кабель силовой из слов клиента, позиция ${String(i + 1)}`,
    );
    const dialog = await openSendDialog(page, width, words);
    await expect(dialog.getByRole("heading", { name: "Как назвать партнёру" })).toBeVisible();
    const send = dialog.getByRole("button", { name: "Отправить письмо" });
    const viewport = page.viewportSize();
    // окно целиком в экране, подвал с кнопками виден без прокрутки страницы
    await expect(send).toBeInViewport({ ratio: 1 });
    await expect(dialog.getByRole("button", { name: "Отмена" })).toBeInViewport({ ratio: 1 });
    expect(
      await page.evaluate(
        `(() => { const el = document.querySelector(".ant-modal-body"); return el.scrollHeight > el.clientHeight; })()`,
      ),
    ).toBe(true);
    const box = await dialog.boundingBox();
    expect(box && viewport && box.y + box.height <= viewport.height).toBe(true);
    // «Подставить все» заполняет все поля; длинное название видно целиком, без многоточия
    await dialog.getByRole("button", { name: "Подставить все" }).click();
    const first = dialog.getByRole("textbox", {
      name: "Как назвать партнёру, строка 1",
      exact: true,
    });
    await expect(first).toHaveValue(LONG);
    expect(
      await page.evaluate(
        `(() => { const el = document.querySelector('textarea[aria-label="Как назвать партнёру, строка 1"]'); return el.scrollHeight <= el.clientHeight; })()`,
      ),
    ).toBe(true);
    // номер строки стоит на уровне первой строки текста поля
    const num = await dialog.locator(".pf-send-names-n").first().boundingBox();
    const fieldBox = await first.boundingBox();
    expect(num && fieldBox && Math.abs(num.y - fieldBox.y) <= 8).toBe(true);
    await settledScreenshot(page, "send-names-13");
    await expectNoViolations(page, `окно отправки, 13 строк, ${String(width)}`);
    expect(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")).toBe(
      true,
    );
    await send.click();
    await expect(
      page.getByText(/^Заказ оформлен\. Итог письма партнёру — в карточке заказа/),
    ).toBeVisible();
  });
}
