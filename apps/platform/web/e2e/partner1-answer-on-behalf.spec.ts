import { type Locator, type Page, expect, test } from "@playwright/test";

import { loginAndWait, partnerCard, spaGoto, waitForMotionEnd } from "./support/app";
import { expectNoViolations } from "./support/axe";
import { chooseOption, chooseOrAddAddressee } from "./support/fields";

// ПАРТНЁР-ЗА-1 на MSW, 1512 и 390 px, axe WCAG 2.1 AA: партнёр ответил письмом, а не в кабинете — снабженец вносит его
// ответ на запрос цены (8 строк: цена, наличие, срок, аналог, «нет предложения»), видит результат и откуда он пришёл;
// в карточке партнёра подтверждает актуальность выбранной цены. Снимки — в E2E_SCREENSHOT_DIR (docs/screens/partner1).
const CALC = "ЗВ-2026-097";
const PARTNER = "ООО «Вымышленная Сталь»";
const STORE = "rt-pf-mock-stock-v1";
const WIDTHS = [1512, 390] as const;
const NAMES = [
  "Контактор КМ-40",
  "Кабель ВВГ 3×2,5",
  "Насос циркуляционный",
  "Задвижка стальная DN50",
  "Датчик давления",
  "Реле промежуточное",
  "Автомат защиты 25А",
  "Клемма пружинная",
];

/** Заполняет форму ответа: цена, срок, наличие у каждой строки, «нет предложения» у седьмой, откуда пришло. */
async function fillAnswer(page: Page, form: Locator, noOffer = true): Promise<void> {
  const rows = form.locator(".pf-answer-table > [role=rowgroup]").nth(1).getByRole("row");
  await chooseOption(form.getByLabel("Валюта"), "USD");
  for (let index = 0; index < NAMES.length; index += 1) {
    const line = rows.nth(index);
    if (noOffer && index === 6) {
      await line.getByRole("checkbox", { name: "Нет предложения" }).check();
      continue;
    }
    await line
      .getByRole("textbox", { name: `Цена за ед., строка ${String(index + 1)}` })
      .fill(`${String(10 + index)},50`);
    await line.getByRole("textbox", { name: "Срок, дн." }).fill(String(7 + index));
    if (index % 2 === 0)
      await chooseOption(line.getByRole("combobox", { name: "Наличие" }), "В наличии");
    if (index === 3)
      await line.getByRole("textbox", { name: "Аналог" }).fill("Датчик давления 0–10 бар");
  }
  await chooseOption(form.getByLabel("Как пришло"), "Письмо");
  await form.getByLabel("От кого").fill("Отдел продаж завода");
  // окно открывается с начала: валюта и срок цены в кадре
  await form.locator(".ant-modal-body").evaluate((node) => {
    node.scrollTop = 0;
  });
}

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!dir) return;
  await expect(page.locator(".ant-message-notice")).toHaveCount(0, { timeout: 15_000 });
  await waitForMotionEnd(page);
  await page.waitForTimeout(400);
  const width = page.viewportSize()?.width ?? 0;
  await page.screenshot({ path: `${dir}/${name}-${String(width)}.png`, fullPage: true });
}

/** Снимок высокой страницы: боковое окно прокручивается внутри, а кадру нужна вся карточка целиком. */
async function tallShot(page: Page, name: string, card: Locator): Promise<void> {
  const size = page.viewportSize();
  const dir = process.env["E2E_SCREENSHOT_DIR"];
  if (!size || !dir) return;
  if (size.width < 600) {
    // на телефоне карточка — лист со своей прокруткой: снимок самой карточки
    await waitForMotionEnd(page);
    await card.screenshot({ path: `${dir}/${name}-${String(size.width)}.png` });
    return;
  }
  await page.setViewportSize({ width: size.width, height: 2000 });
  await shot(page, name);
  await page.setViewportSize(size);
}

/** Запрос партнёру уходит через форму; в журнале у него 8 строк вместо двух расчётных — как после большой заявки. */
async function sendRequestWithEightLines(page: Page): Promise<void> {
  await spaGoto(page, `/erp/calc/${encodeURIComponent(CALC)}`);
  await page.getByRole("button", { name: "Запросить цену у партнёра" }).click();
  const request = page.getByRole("region", { name: `Запросить цену у партнёра · ${CALC}` });
  await chooseOrAddAddressee(page, PARTNER, "Партнёр");
  await request.getByRole("button", { name: "Отправить запрос" }).click();
  await expect(page.getByText("Запрос ушёл на sales@steel.example")).toBeVisible();
  await page.evaluate(`(() => {
    const names = ${JSON.stringify(NAMES)};
    const state = JSON.parse(window.localStorage.getItem(${JSON.stringify(STORE)}) || "{}");
    const last = state.priceRequests[state.priceRequests.length - 1];
    last.lines = names.map((name, index) => ({
      lineId: 9000 + index,
      name,
      article: "A-" + (index + 1),
      quantity: 10 * (index + 1),
      unit: "шт.",
    }));
    window.localStorage.setItem(${JSON.stringify(STORE)}, JSON.stringify(state));
  })()`);
  await page.reload();
  await expect(
    page.getByRole("heading", { level: 1, name: `Расчёт по заявке ${CALC}` }),
  ).toBeVisible();
}

test.describe("ПАРТНЁР-ЗА-1: ответ партнёра вносит сотрудник", () => {
  test.skip(({ isMobile }) => isMobile, "ширины задаёт сам сценарий");

  for (const width of WIDTHS) {
    test(`ответ на запрос цены и подтверждение цен, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await sendRequestWithEightLines(page);

      const journal = page.getByRole("list", { name: "Запросы цены у партнёров" });
      await expect(journal.getByText("Ждёт ответа")).toBeVisible();
      await journal.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `запрос ждёт ответа ${String(width)}`);
      await shot(page, "1-request-waiting");

      await journal.getByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }).click();
      const form = page.getByRole("dialog", { name: `Ответ партнёра · ${PARTNER}` });
      await expect(form.getByRole("textbox", { name: "Цена за ед., строка 8" })).toBeVisible();
      // пока форма открыта, кнопки под запросом спрятаны
      await expect(
        journal.getByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }),
      ).toBeHidden();
      await fillAnswer(page, form);
      await expectNoViolations(page, `форма ответа ${String(width)}`);
      await waitForMotionEnd(page);
      await shot(page, "2-answer-form-filled");

      await form.getByRole("button", { name: "Сохранить ответ" }).click();
      const result = journal.getByRole("list", { name: "Ответ партнёра по строкам" });
      await expect(result.getByText("Нет предложения")).toBeVisible();
      await expect(
        journal.getByText(/Внёс Демо Снабженцев · Письмо · Отдел продаж завода/),
      ).toBeVisible();
      await expect(journal.getByText("Ответ получен")).toBeVisible();
      await journal.scrollIntoViewIfNeeded();
      await expectNoViolations(page, `запрос после ответа ${String(width)}`);
      await shot(page, "3-request-answered");

      await spaGoto(page, "/crm/clients?partner=2&panel=open&tab=card");
      // на телефоне пустое боковое окно «Объект не выбран» ложится поверх карточки — сворачиваем
      const collapse = page.getByRole("button", { name: /Свернуть/ });
      if (await collapse.isVisible().catch(() => false)) await collapse.click();
      const card = partnerCard(page, "АО «Южный Металл»");
      await expect(card.getByRole("button", { name: "Подтвердить актуальность" })).toBeVisible();
      await card
        .getByRole("checkbox", { name: /^Выбрать:/ })
        .first()
        .check();
      await expect(card.getByRole("button", { name: "Подтвердить выбранные (1)" })).toBeVisible();
      await tallShot(page, "4-partner-prices-picked", card);
      await card.getByRole("button", { name: "Подтвердить выбранные (1)" }).click();
      const dialog = page.getByRole("dialog", { name: "Подтвердить актуальность цен" });
      await chooseOption(dialog.getByLabel("Как пришло"), "Звонок");
      await dialog.getByLabel("От кого").fill("Иванов И.");
      await expectNoViolations(page, `подтверждение цен ${String(width)}`);
      await shot(page, "5-confirm-dialog");
      await dialog.getByRole("button", { name: "Подтвердить" }).click();
      await expect(dialog).toBeHidden();
      await expectNoViolations(page, `цены партнёра ${String(width)}`);
      await tallShot(page, "6-partner-prices-confirmed", card);
    });
  }

  for (const width of WIDTHS) {
    test(`ответ партнёра с экрана заказа, ${String(width)} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 982 });
      await loginAndWait(page, "supply@demo.example");
      await spaGoto(page, "/erp/stock?view=orders");
      await page.getByRole("link", { name: "Создать заказ" }).click();
      const create = page.getByRole("main");
      await chooseOrAddAddressee(page, PARTNER, "Партнёр");
      await create.getByRole("button", { name: /^Строки/, expanded: false }).click();
      const product = create.getByRole("combobox", { name: "Товар, строка 1" });
      await product.click();
      await product.pressSequentially("перевод");
      await page.getByTitle(/Перевод стрелочный Р65 марки 1\/11/).click();
      await create.getByRole("spinbutton", { name: "Количество, строка 1" }).fill("4");
      await create.getByRole("button", { name: "Создать черновик" }).click();
      const heading = page.getByRole("heading", { level: 1, name: /^Заказ партнёру / });
      await expect(heading).toBeVisible();
      const number = (await heading.innerText()).replace("Заказ партнёру ", "");
      // в черновике восемь строк без цены, как после большой заявки
      await page.evaluate(`(() => {
        const names = ${JSON.stringify(NAMES)};
        const state = JSON.parse(window.localStorage.getItem(${JSON.stringify(STORE)}) || "{}");
        const order = state.orders.find((o) => o.number === ${JSON.stringify(number)});
        const base = order.lines[0];
        order.lines = names.map((name, index) => ({
          ...base, id: 9500 + index, lineId: null, name, article: "A-" + (index + 1),
          quantity: 10 * (index + 1), unit: "шт.", unitPrice: null,
        }));
        window.localStorage.setItem(${JSON.stringify(STORE)}, JSON.stringify(state));
      })()`);
      await page.reload();
      await page.getByRole("button", { name: "Запросить цену" }).click();
      await page
        .getByRole("dialog", { name: /^Запросить цену/ })
        .getByRole("button", { name: "Отправить запрос" })
        .click();
      await expect(page.getByText(/Запрос цены отправлен .* — ждём ответа\./)).toBeVisible();
      const journal = page.getByRole("list", { name: "Запросы цены у партнёров" });
      await journal.scrollIntoViewIfNeeded();
      await shot(page, "7-order-request");

      await journal.getByRole("button", { name: `Внести ответ партнёра «${PARTNER}»` }).click();
      const form = page.getByRole("dialog", { name: `Ответ партнёра · ${PARTNER}` });
      await fillAnswer(page, form, false);
      await expectNoViolations(page, `форма ответа на экране заказа ${String(width)}`);
      await waitForMotionEnd(page);
      await shot(page, "8-order-answer-form");
      await form.getByRole("button", { name: "Сохранить ответ" }).click();
      await expect(journal.getByText("Ответ получен")).toBeVisible();
      // цены легли в строки черновика: просьба внести их руками пропала
      await expect(page.getByText(/Внесите в «Изменить»/)).toBeHidden();
      await expectNoViolations(page, `заказ после ответа ${String(width)}`);
      await shot(page, "9-order-answered");
    });
  }
});
